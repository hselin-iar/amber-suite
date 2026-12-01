"""Recorded LLM replays for compliance specialist (DOC4 B4; fixtures/llm/compliance/).

Run: `uv run python -m tests.integration.compliance.replays`. Replays are recorded through
the real ComplianceSpecialist shell, AgentLoop, LLMGateway, and FakeOpenAIServer + reportlab PDFs.
"""

from __future__ import annotations

import asyncio
import io
import json
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import httpx
from reportlab.pdfgen.canvas import Canvas

from amber.core.contract import Access, Request
from amber.core.contract.base import SCHEMA_VERSION
from amber.core.contract.envelope import Envelope
from amber.core.contract.evidence import Locator
from amber.core.contract.finding import Finding
from amber.core.evidence import DocumentReader
from amber.core.ingest import (
    InMemoryDocumentRepo,
    OriginalStore,
    Provenance,
    load_ingest_config,
    register_document,
)
from amber.core.llm import LLMGateway, RecordingTransport, ReplayTransport
from amber.core.llm.egress_stub import StubEgressGuard, stub_http_client_factory
from amber.core.specialist import BudgetCaps, ProfileView, RunContext, VerifierHandle
from amber.core.store import ScopeGuard, open_store, sqlite_url
from amber.core.store.repos import EventContext
from amber.core.verifier import Verifier
from amber.core.wiring import (
    RunBlobs,
    RunEvents,
    StoreHandle,
    build_run_context,
    load_jurisdiction,
    load_rulepack,
    sink_writer,
)
from amber.specialists.compliance.specialist import ComplianceSpecialist
from tests.fakes import FakeBlobStore, FakeClock, FakeEventSink
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply
from tests.unit.llm.helpers import ENV, counter_ids, fixed_clock, standard_models

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "llm" / "compliance"
PROVENANCE = Provenance(origin="synthetic", generator_version="B4-fixtures-1", seed=4101)

SPEC_LINE = "The generator set shall provide rated output power of at least 2000 kW at 0.8 PF."
SUB_LINE = "Submittal rating: rated output power 2000 kW standby."
EV_KEY_SPEC = "PART 2 PRODUCTS\n2.1 RATINGS AND PERFORMANCE\n" + SPEC_LINE
SUB_LINES = (
    "Maker: Caterpillar",
    "Model: 3516C",
    SUB_LINE,
)


def _pdf_bytes(lines: tuple[str, ...]) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, invariant=1)
    y = 750
    for line in lines:
        c.drawString(72, y, line)
        y -= 20
    c.showPage()
    c.save()
    return buf.getvalue()


SPEC_PDF = _pdf_bytes(("PART 2 PRODUCTS", "2.1 RATINGS AND PERFORMANCE", SPEC_LINE))
SUB_PDF = _pdf_bytes(SUB_LINES)


class _NoFindings:
    def get(self, finding_id: str) -> Finding:
        raise KeyError(finding_id)

    def for_result(self, result_id: str) -> list[Finding]:
        return []


class _NoRegistries:
    def sources(self) -> list[str]:
        return []

    async def query(self, source_id: str, query: Mapping[str, str]) -> list[Mapping[str, Any]]:
        del source_id, query
        return []


def build_pdf_fixture_docs(tmp_path: Path) -> tuple[DocumentReader, Verifier, dict[str, str]]:
    """Register synthetic spec + submittal PDFs into real DocumentReader + Verifier."""
    repo = InMemoryDocumentRepo()
    originals = OriginalStore(tmp_path / "originals")
    spec_rec = register_document(
        repo,
        originals,
        scope_id="SCOPE-1",
        data=SPEC_PDF,
        doc_type="requirement",
        provenance=PROVENANCE,
    )
    sub_rec = register_document(
        repo, originals, scope_id="SCOPE-1", data=SUB_PDF, doc_type="bid", provenance=PROVENANCE
    )
    docs = DocumentReader(
        repo, originals, load_ingest_config(), scope_ids={"SCOPE-1"}, temp_dir=tmp_path / "tmp"
    )
    return docs, Verifier(docs), {"spec": spec_rec.document_id, "sub": sub_rec.document_id}


def _find_char_span(docs: DocumentReader, doc_id: str, needle: str) -> list[int]:
    txt = docs.page(doc_id, 1).text
    pos = txt.index(needle)
    return [pos, pos + len(needle)]


def _expected_ev_id(docs: DocumentReader, doc_id: str, quote: str) -> str:
    span = _find_char_span(docs, doc_id, quote)
    ev = docs.cite(doc_id, Locator(page=1, bbox=None, char_span=(span[0], span[1])), quote)
    return ev.evidence_id


def gateway_over(transport: httpx.AsyncBaseTransport, profile: str) -> LLMGateway:
    return LLMGateway(
        standard_models(),
        profile,
        get_http_client=stub_http_client_factory(StubEgressGuard(), transport),
        environ=ENV,
        clock=fixed_clock(),
        new_id=counter_ids(),
    )


def _call(cid: str, name: str, args: dict[str, object]) -> Reply:
    return Reply(tool_calls=((cid, name, json.dumps(args)),), finish_reason="tool_calls")


def _claims(*claims: dict[str, object]) -> Reply:
    return Reply(content=json.dumps({"claims": list(claims)}))


def _claim(cid: str, field: str, value: str, ev_id: str) -> dict[str, object]:
    return {
        "claim_id": cid,
        "statement": f"The document states {field} as {value}.",
        "field": field,
        "value": value,
        "unit": "kW",
        "kind": "extraction",
        "evidence_ids": [ev_id],
    }


@dataclass(frozen=True)
class ReplayScenario:
    name: str
    tool: str
    profile: str
    size: str


SCENARIOS: dict[str, ReplayScenario] = {
    s.name: s
    for s in (
        ReplayScenario("build_medium", "compliance.build_requirement_set", "cloud", "medium"),
        ReplayScenario("submittal_medium", "compliance.check_submittal", "cloud", "medium"),
        ReplayScenario("candidate_small", "compliance.check_candidate", "cloud", "small"),
    )
}


def _build_replies(
    scenario: ReplayScenario, docs: DocumentReader, doc_ids: dict[str, str]
) -> list[Reply]:
    spec_id = doc_ids["spec"]
    sub_id = doc_ids["sub"]
    spec_span = _find_char_span(docs, spec_id, SPEC_LINE)
    sub_span = _find_char_span(docs, sub_id, SUB_LINE)
    ev_spec = _expected_ev_id(docs, spec_id, SPEC_LINE)
    ev_sub = _expected_ev_id(docs, sub_id, SUB_LINE)

    build_phase = [
        _call("b1", "list_documents", {}),
        _call("b2", "outline_spec", {"document_id": spec_id}),
        _call(
            "b3",
            "cite",
            {
                "document_id": spec_id,
                "locator": {"page": 1, "bbox": None, "char_span": spec_span},
                "quote": SPEC_LINE,
            },
        ),
        Reply(content="Specification requirements collected."),
        _claims(_claim("rc1", "rated_output_power", "2000 kW", ev_spec)),
    ]
    if scenario.tool == "compliance.build_requirement_set":
        return build_phase

    claims_phase = [
        _call("c1", "list_documents", {}),
        _call("c2", "read_page", {"document_id": sub_id, "page": 1}),
        _call(
            "c3",
            "cite",
            {
                "document_id": sub_id,
                "locator": {"page": 1, "bbox": None, "char_span": sub_span},
                "quote": SUB_LINE,
            },
        ),
        Reply(content="Submittal evidence collected."),
        _claims(_claim("sc1", "rated_output_power", "2000 kW", ev_sub)),
    ]
    return [*build_phase, *claims_phase]


def make_integration_context(
    tmp_path: Path,
    *,
    scenario: ReplayScenario,
    mode: str,
    llm: LLMGateway,
    store: Any,
    docs: DocumentReader,
    verifier: Verifier,
    doc_ids: dict[str, str],
) -> tuple[RunContext, FakeEventSink]:
    spec_id = doc_ids["spec"]
    sub_id = doc_ids["sub"]
    if scenario.tool == "compliance.build_requirement_set":
        task: dict[str, Any] = {
            "spec_document_ids": [spec_id],
            "spec_sections": ["26 32 15"],
            "equipment_class": "generator_diesel",
            "item_id": "IT-1",
        }
        req_docs = [spec_id]
    elif scenario.tool == "compliance.check_submittal":
        task = {
            "spec_document_ids": [spec_id],
            "spec_sections": ["26 32 15"],
            "equipment_class": "generator_diesel",
            "submittal_id": "SUB-SYN-1",
            "submittal_revision": "R0",
            "submittal_document_ids": [sub_id],
            "offered_items": [{"item_id": "IT-1"}],
        }
        req_docs = [spec_id, sub_id]
    else:
        task = {
            "spec_document_ids": [spec_id],
            "spec_sections": ["26 32 15"],
            "equipment_class": "generator_diesel",
            "item_id": "IT-1",
            "candidate_document_ids": [sub_id],
            "bidder_scope_id": "SCOPE-1",
            "origin": "direct",
        }
        req_docs = [spec_id, sub_id]

    clock = FakeClock()
    sink = FakeEventSink()
    blob_store = FakeBlobStore()
    req = Request(
        schema_version=SCHEMA_VERSION,
        request_id=f"REQ-{scenario.name}",
        correlation_id=f"COR-{scenario.name}",
        caller="amber",
        project_id="PRJ-SYN",
        package_id="PKG-SYN",
        document_ids=req_docs,
        jurisdiction_profile_id="private_us_conservative",
        deployment_profile_id=scenario.profile,
        task=task,
    )
    caps = BudgetCaps(tools=40, tokens=200_000, wall_ms=120_000)
    profile = ProfileView(
        id=scenario.profile,
        hash="0" * 64,
        kind="cloud" if scenario.profile == "cloud" else "private",
        version=1,
        location_policy="CLOUD_ALLOWED" if scenario.profile == "cloud" else "LOCAL_ONLY",
        web_mode="OFFLINE_SNAPSHOT",
        max_budgets={"small": caps, "medium": caps, "large": caps},
        handoff_gate="auto",
        max_parallel_units=2,
    )
    run_id = f"RUN-{scenario.name}-{mode}"
    ctx = build_run_context(
        request=req,
        specialist_id="spec_submittal_compliance",
        tool=scenario.tool,
        size=scenario.size,  # type: ignore[arg-type]
        mode="agentic" if mode == "agentic" else "pipeline",
        access=Access(roles=["submittal_reviewer"], price_view=False),
        scope_ids=frozenset({"SCOPE-1"}),
        profile=profile,
        jurisdiction=load_jurisdiction("private_us_conservative"),
        rulepack=load_rulepack("compliance"),
        clock=clock,
        llm=llm,
        docs=docs,
        findings=_NoFindings(),
        store=store,
        registries=_NoRegistries(),
        events=RunEvents(
            EventContext(
                run_id=run_id,
                request_id=req.request_id,
                correlation_id=req.correlation_id,
                scope_id="SCOPE-1",
                clock=clock,
                span_id="SP-COMP",
                actor="agent",
                specialist="spec_submittal_compliance",
                node_id="N-COMP",
            ),
            sink_writer(sink),
        ),
        blobs=RunBlobs(blob_store, "SCOPE-1"),
        verifier=cast(VerifierHandle, verifier),
        run_id=run_id,
    )
    return ctx, sink


async def record_scenario(name: str) -> Envelope:
    scenario = SCENARIOS[name]
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        store = await open_store(sqlite_url(tmp_path / "rec.db"))
        try:
            docs, verifier, doc_ids = build_pdf_fixture_docs(tmp_path)
            replies = _build_replies(scenario, docs, doc_ids)
            server = FakeOpenAIServer().script(*replies)
            recorder = RecordingTransport(server.transport())
            guard = ScopeGuard.for_run(
                ["SCOPE-1"], Access(roles=["submittal_reviewer"], price_view=False)
            )
            sh = StoreHandle(store, guard, "SCOPE-1")
            ctx, _sink = make_integration_context(
                tmp_path,
                scenario=scenario,
                mode="agentic",
                llm=gateway_over(recorder, scenario.profile),
                store=sh,
                docs=docs,
                verifier=verifier,
                doc_ids=doc_ids,
            )
            env = await ComplianceSpecialist().run(scenario.tool, ctx.request, ctx)
            recorder.save(FIXTURES / f"{name}.json", specialist="compliance", name=name)
            return env
        finally:
            await store.stop()
            store.close()


def replay_gateway(name: str) -> tuple[LLMGateway, ReplayTransport]:
    replay = ReplayTransport.load(FIXTURES / f"{name}.json")
    return gateway_over(replay, SCENARIOS[name].profile), replay


def record_all() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for name in SCENARIOS:
        env = asyncio.run(record_scenario(name))
        print(f"recorded {name}: status={env.status}, findings={len(env.findings)}")


if __name__ == "__main__":
    record_all()
