"""Step B4 unit tests: plan_core, tools, pre_core gates, prompts, and local_safe schemas."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract import Access, Request
from amber.core.contract.base import SCHEMA_VERSION
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.finding import Finding
from amber.core.contract.ids import evidence_id
from amber.core.contract.registries import ErrorCode, EvidenceSide, EvidenceTier
from amber.core.ingest.models import Cell, DocumentRecord, PageData, TableData, Token
from amber.core.llm import LLMGateway, load_models
from amber.core.llm.local_safe import lint as lint_local_safe
from amber.core.llm.local_safe import to_local_safe
from amber.core.specialist import BudgetCaps, ProfileView, RunContext
from amber.core.store import ScopeGuard, open_store, sqlite_url
from amber.core.store.repos import EventContext
from amber.core.tools import BudgetExhausted, evidence_ledger, record_evidence
from amber.core.wiring import (
    CONFIG_ROOT,
    RunBlobs,
    RunEvents,
    StoreHandle,
    build_run_context,
    load_jurisdiction,
    load_rulepack,
    sink_writer,
)
from amber.specialists.compliance.domain import linter
from amber.specialists.compliance.models import (
    AddendumOp,
    ClaimDraft,
    DeclarationDraft,
    RequirementDraft,
    RequirementRecord,
    RunState,
)
from amber.specialists.compliance.prompts import (
    COMPLIANCE_PROMPTS,
    LocalClaimDraft,
    LocalRequiredValue,
    LocalRequirementDraft,
)
from amber.specialists.compliance.rules.ids import CHECK_STALE_SET
from amber.specialists.compliance.specialist import ComplianceSpecialist
from amber.specialists.compliance.store import (
    RequirementRepo,
    RequirementSetRec,
    RequirementSetRepo,
)
from amber.specialists.compliance.tools import build_toolset
from tests.fakes import FakeBlobStore, FakeClock, FakeEventSink

SPEC_TEXT = (
    "PART 2 PRODUCTS\n"
    "2.1 RATINGS AND PERFORMANCE\n"
    "Referenced UL 2200, Ed. 2012 - Stationary Engine Generator Assemblies.\n"
    "The generator set shall provide rated output power of at least 2000 kW at 0.8 PF.\n"
)
SUB_TEXT = (
    "Maker: Caterpillar\n"
    "Model: 3516C\n"
    "Submittal Datasheetrated: rated output power 2000 kW standby.\n"
)


@dataclass
class FakeComplianceDocs:
    scope_ids: frozenset[str]
    docs: Mapping[str, tuple[str, str, str]]
    """doc_id -> (scope_id, doc_type, text)"""
    tables_by_doc: Mapping[str, tuple[TableData, ...]] = ()  # type: ignore[assignment]

    def document(self, document_id: str) -> DocumentRecord:
        if document_id not in self.docs:
            raise KeyError(document_id)
        scope, dtype, _ = self.docs[document_id]
        return DocumentRecord(
            document_id=document_id,
            scope_id=scope,
            doc_type=dtype,
            version="1",
            document_version_hash="sha-" + document_id,
            path=None,
            page_count=1,
        )

    def page_count(self, document_id: str) -> int:
        return 1

    def page(self, document_id: str, page_no: int) -> PageData:
        _, _, text = self.docs[document_id]
        return PageData(
            document_id=document_id,
            page_no=page_no,
            width=612.0,
            height=792.0,
            rotation=0,
            route="text",
            tokens=(),
            text=text,
            tables=tuple(self.tables_by_doc.get(document_id, ()))
            if isinstance(self.tables_by_doc, dict)
            else (),
        )

    def tokens(self, document_id: str, page_no: int) -> tuple[Token, ...]:
        return ()

    def tables(self, document_id: str) -> tuple[TableData, ...]:
        if isinstance(self.tables_by_doc, dict):
            return self.tables_by_doc.get(document_id, ())
        return ()

    def cite(
        self,
        document_id: str,
        locator: Locator,
        quote: str | None = None,
        data_class: Any = None,
        *,
        side: str | None = None,
        tier: str | None = None,
        claim_supported: str | None = None,
    ) -> Evidence:
        del data_class, side, tier
        q = quote or ""
        return Evidence(
            evidence_id=evidence_id([document_id, locator.page, q]),
            tier=EvidenceTier.DOCUMENT_TEXT,
            side=EvidenceSide.REQUIREMENT,
            document_id=document_id,
            document_version_hash="sha-" + document_id,
            locator=locator,
            content_hash="ch-" + document_id,
            quote=q,
            verified=False,
            claim_supported=claim_supported,
        )

    def open_original(self, document_id: str) -> Path:
        raise FileNotFoundError(document_id)


class _FakeVerifier:
    def verify(
        self, evidence: Evidence, claim: Any = None, *, finding_id: str | None = None
    ) -> Any:
        del claim, finding_id
        return type(
            "Res",
            (),
            {
                "evidence_id": evidence.evidence_id,
                "verified": bool(evidence.quote),
                "message": "ok",
                "checks": {},
            },
        )()

    def verify_finding(
        self,
        finding: Finding,
        evidence: Mapping[str, Evidence],
        claims: Mapping[str, Any] | None = None,
    ) -> list[Any]:
        del claims
        return [self.verify(evidence[eid]) for eid in finding.evidence_ids if eid in evidence]


class _NoStore:
    write_scope = "SCOPE-1"

    def repo(self, repo_type: Any) -> Any:
        raise NotImplementedError(repo_type)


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


def _profile(location_policy: str = "CLOUD_ALLOWED") -> ProfileView:
    caps = BudgetCaps(tools=30, tokens=100_000, wall_ms=60_000)
    return ProfileView(
        id="cloud" if location_policy == "CLOUD_ALLOWED" else "private",
        hash="0" * 64,
        kind="cloud" if location_policy == "CLOUD_ALLOWED" else "private",
        version=1,
        location_policy=location_policy,  # type: ignore[arg-type]
        web_mode="OFFLINE_SNAPSHOT",
        max_budgets={"small": caps, "medium": caps, "large": caps},
        handoff_gate="auto",
        max_parallel_units=2,
    )


def _make_ctx(
    tool: str,
    task: dict[str, Any],
    doc_ids: list[str],
    *,
    docs: FakeComplianceDocs | None = None,
    store: Any = None,
    location_policy: str = "CLOUD_ALLOWED",
    req_mode: str = "OFFLINE_SNAPSHOT",
) -> RunContext:
    clock = FakeClock()
    sink = FakeEventSink()
    blob_store = FakeBlobStore()
    req = Request(
        schema_version=SCHEMA_VERSION,
        request_id="REQ-B4-1",
        correlation_id="COR-B4-1",
        caller="amber",
        project_id="PRJ-1",
        package_id="PKG-1",
        document_ids=doc_ids,
        jurisdiction_profile_id="private_us_conservative",
        deployment_profile_id="cloud",
        mode=req_mode,  # type: ignore[arg-type]
        task=task,
    )
    fdocs = docs or FakeComplianceDocs(
        scope_ids=frozenset({"SCOPE-1"}),
        docs={
            "DOC-SPEC": ("SCOPE-1", "spec", SPEC_TEXT),
            "DOC-SUB": ("SCOPE-1", "SD-03", SUB_TEXT),
        },
    )
    return build_run_context(
        request=req,
        specialist_id="spec_submittal_compliance",
        tool=tool,
        size="medium",
        mode="pipeline",
        access=Access(roles=["submittal_reviewer"], price_view=False),
        scope_ids=frozenset({"SCOPE-1"}),
        profile=_profile(location_policy),
        jurisdiction=load_jurisdiction("private_us_conservative"),
        rulepack=load_rulepack("compliance"),
        clock=clock,
        llm=LLMGateway(load_models(CONFIG_ROOT / "models.yaml"), "cloud", environ={}),
        docs=fdocs,
        findings=_NoFindings(),
        store=store or _NoStore(),
        registries=_NoRegistries(),
        events=RunEvents(
            EventContext(
                run_id="RUN-B4-1",
                request_id=req.request_id,
                correlation_id=req.correlation_id,
                scope_id="SCOPE-1",
                clock=clock,
                span_id="SP-1",
                actor="agent",
                specialist="spec_submittal_compliance",
                node_id="N-1",
            ),
            sink_writer(sink),
        ),
        blobs=RunBlobs(blob_store, "SCOPE-1"),
        verifier=_FakeVerifier(),
        run_id="RUN-B4-1",
    )


@pytest.mark.asyncio
async def test_plan_core_phases_by_tool(tmp_path: Path) -> None:
    spec = ComplianceSpecialist()

    # 1) build_requirement_set -> build only, units=None
    ctx_build = _make_ctx(
        "compliance.build_requirement_set",
        {"spec_document_ids": ["DOC-SPEC"], "equipment_class": "generator_diesel"},
        ["DOC-SPEC"],
    )
    task_build = spec.tools["compliance.build_requirement_set"].task_model.model_validate(
        ctx_build.request.task
    )
    await spec.pre_core("compliance.build_requirement_set", task_build, ctx_build)
    plan_build = spec.plan_core(ctx_build)
    assert [p.name for p in plan_build.phases] == ["build"]
    assert plan_build.units is None

    # 2) Store fresh & stale sets on SQLite WAL
    store = await open_store(sqlite_url(tmp_path / "b4_plan.db"))
    try:
        guard = ScopeGuard.for_run(
            ["SCOPE-1"], Access(roles=["submittal_reviewer"], price_view=False)
        )
        set_repo = RequirementSetRepo(store)
        req_repo = RequirementRepo(store)
        sh = StoreHandle(store, guard, "SCOPE-1")

        rset = RequirementSetRec(
            requirement_set_id="RS-FRESH-1",
            result_id="RES-0",
            source_doc_hashes={"DOC-SPEC": "sha-DOC-SPEC"},
            precedence_hash="h",
            dictionary_version="d1",
            rule_pack_version="r1",
            equipment_class="generator_diesel",
            item_id="IT-1",
            freshness="fresh",
            created_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        req_rec = RequirementRecord(
            requirement_id="REQ-263215-2.1-PWR-01",
            requirement_set_id="RS-FRESH-1",
            draft=RequirementDraft(
                source_kind="spec_part2",
                section="26 32 15",
                article="2.1",
                span_evidence_id="EV-1",
                term="rated output power",
                parameter="rated_output_power",
                operator="ge",
                value=Decimal("2000"),
                unit="kW",
                obligation_word="shall",
            ),
            obligation="required",
            safety_class=False,
            must_check=True,
            status="active",
            canonical_unit="kW",
            normalized_value=Decimal("2000"),
        )
        await set_repo.save(rset, guard=guard, scope_id="SCOPE-1")
        await req_repo.save_many(guard, "SCOPE-1", [req_rec])

        sub_task = {
            "requirement_set_id": "RS-FRESH-1",
            "submittal_id": "SUB-1",
            "submittal_revision": "R0",
            "submittal_document_ids": ["DOC-SUB"],
            "offered_items": [{"item_id": "IT-1"}],
        }
        ctx_fresh = _make_ctx("compliance.check_submittal", sub_task, ["DOC-SUB"], store=sh)
        parsed_sub = spec.tools["compliance.check_submittal"].task_model.model_validate(sub_task)
        st_fresh: RunState = await spec.pre_core(
            "compliance.check_submittal", parsed_sub, ctx_fresh
        )
        assert st_fresh.needs_build is False
        plan_fresh = spec.plan_core(ctx_fresh)
        assert [p.name for p in plan_fresh.phases] == ["claims", "reread"]
        assert plan_fresh.units is not None
        assert [u.unit_id for u in plan_fresh.units] == ["DOC-SUB"]
        assert plan_fresh.phases[0].per_unit is True

        # Small size keeps units=None even on check_submittal
        import dataclasses

        plan_small = spec.plan_core(dataclasses.replace(ctx_fresh, size="small"))
        assert plan_small.units is None
        assert plan_small.phases[0].per_unit is False

        # Mark stale -> build + claims + reread and CHECK_STALE_SET fail logged
        await set_repo.set_freshness(guard, "SCOPE-1", "RS-FRESH-1", "stale")
        ctx_stale = _make_ctx(
            "compliance.check_submittal", sub_task, ["DOC-SPEC", "DOC-SUB"], store=sh
        )
        st_stale: RunState = await spec.pre_core(
            "compliance.check_submittal", parsed_sub, ctx_stale
        )
        assert st_stale.needs_build is True
        assert any(c.check_id == CHECK_STALE_SET and c.result == "fail" for c in st_stale.checks)
        plan_stale = spec.plan_core(ctx_stale)
        assert [p.name for p in plan_stale.phases] == ["build", "claims", "reread"]
        assert plan_stale.units is not None
        assert [u.unit_id for u in plan_stale.units] == ["DOC-SUB"]
        assert plan_stale.phases[1].per_unit is True
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_tools_with_fake_ingest_and_pre_core_gates() -> None:
    stitched_table_1 = TableData(
        table_id="T1",
        page_no=1,
        header=(Cell("Item", bbox=(0, 0, 50, 10)), Cell("kW", bbox=(50, 0, 100, 10))),
        rows=((Cell("G1", bbox=(0, 10, 50, 20)), Cell("2000", bbox=(50, 10, 100, 20))),),
    )
    fdocs = FakeComplianceDocs(
        scope_ids=frozenset({"SCOPE-1"}),
        docs={
            "DOC-SPEC": ("SCOPE-1", "spec", SPEC_TEXT),
            "DOC-SUB": ("SCOPE-1", "SD-03", SUB_TEXT),
            "DOC-OTHER": ("SCOPE-OTHER", "SD-03", "Secret"),
        },
        tables_by_doc={"DOC-SPEC": (stitched_table_1,)},
    )
    spec = ComplianceSpecialist()

    # pre_core ONLINE on LOCAL_ONLY -> blocked POLICY_BLOCKED
    ctx_pol = _make_ctx(
        "compliance.build_requirement_set",
        {"spec_document_ids": ["DOC-SPEC"], "equipment_class": "generator_diesel"},
        ["DOC-SPEC"],
        docs=fdocs,
        location_policy="LOCAL_ONLY",
        req_mode="ONLINE",
    )
    env_pol = await spec.run("compliance.build_requirement_set", ctx_pol.request, ctx_pol)
    assert env_pol.status == "blocked"
    assert env_pol.errors[0].code == ErrorCode.POLICY_BLOCKED

    # check_candidate scope mismatch -> blocked SCOPE_VIOLATION
    ctx_cand = _make_ctx(
        "compliance.check_candidate",
        {
            "spec_document_ids": ["DOC-SPEC"],
            "equipment_class": "generator_diesel",
            "candidate_document_ids": ["DOC-OTHER"],
            "bidder_scope_id": "SCOPE-1",
            "origin": "direct",
        },
        ["DOC-SPEC", "DOC-OTHER"],
        docs=fdocs,
    )
    env_cand = await spec.run("compliance.check_candidate", ctx_cand.request, ctx_cand)
    assert env_cand.status == "blocked"
    assert env_cand.errors[0].code == ErrorCode.SCOPE_VIOLATION

    # Unknown requirement_set_id -> error SCHEMA_INVALID (/task/requirement_set_id)
    ctx_unk = _make_ctx(
        "compliance.check_submittal",
        {
            "requirement_set_id": "RS-DOES-NOT-EXIST",
            "submittal_id": "SUB-1",
            "submittal_revision": "R0",
            "submittal_document_ids": ["DOC-SUB"],
            "offered_items": [{"item_id": "IT-1"}],
        },
        ["DOC-SUB"],
        docs=fdocs,
    )
    env_unk = await spec.run("compliance.check_submittal", ctx_unk.request, ctx_unk)
    assert env_unk.status == "error"
    assert env_unk.errors[0].code == ErrorCode.SCHEMA_INVALID
    assert env_unk.errors[0].field == "/task/requirement_set_id"

    # Direct ToolSet checks for all 10 tools + repair LocatedError + scope lock
    ctx_tools = _make_ctx(
        "compliance.check_submittal",
        {
            "spec_document_ids": ["DOC-SPEC"],
            "equipment_class": "generator_diesel",
            "submittal_id": "SUB-1",
            "submittal_revision": "R0",
            "submittal_document_ids": ["DOC-SUB"],
            "offered_items": [{"item_id": "IT-1"}],
        },
        ["DOC-SPEC", "DOC-SUB"],
        docs=fdocs,
    )
    state = RunState(tool="compliance.check_submittal", task=ctx_tools.request.task)
    state.equipment_class = "generator_diesel"
    state.item_id = "IT-1"
    build_ts = build_toolset(ctx_tools, state, "build")
    claims_ts = build_toolset(ctx_tools, state, "claims")
    reread_ts = build_toolset(ctx_tools, state, "reread")
    assert "record_requirement" in build_ts
    assert "record_claim" not in build_ts
    assert "record_claim" in claims_ts
    assert "compare" in claims_ts
    assert set(reread_ts) == {
        "search_doc",
        "read_page",
        "get_table",
        "ocr_page",
        "vlm_page",
        "cite",
        "record_claim",
    }

    ledger: dict[str, Evidence] = {}
    evidence_ledger(ledger)

    outline = await build_ts.call("outline_spec", {"document_id": "DOC-SPEC"}, ctx_tools)
    assert any(n["kind"] == "part" for n in outline.model_dump()["nodes"])
    refs = await build_ts.call("get_references", {"document_id": "DOC-SPEC"}, ctx_tools)
    assert refs.model_dump()["references"][0]["designation"] == "2200"
    sched = await build_ts.call("get_schedule", {"document_id": "DOC-SPEC", "page": 1}, ctx_tools)
    assert sched.model_dump()["sc16_ok"] is True
    dlook = await build_ts.call(
        "lookup_dictionary",
        {"term": "rated output power", "equipment_class": "generator_diesel"},
        ctx_tools,
    )
    assert dlook.model_dump()["entries"][0]["parameter"] == "rated_output_power"
    slook = await build_ts.call("lookup_standard", {"designation": "UL 2200"}, ctx_tools)
    assert slook.model_dump()["on_allowlist"] is False

    # Missing evidence -> LocatedError
    bad_req = await build_ts.call(
        "record_requirement",
        {
            "draft": {
                "source_kind": "spec_part2",
                "section": "26 32 15",
                "article": "2.1",
                "span_evidence_id": "EV-MISSING",
                "term": "rated output power",
                "parameter": "rated_output_power",
                "operator": "ge",
                "value": {"value_kind": "number", "number": 2000},
                "unit": "kW",
                "condition": {"rating_class": "ISO_ESP", "load_pct": 100, "power_factor": 0.8},
                "obligation_word": "shall",
            }
        },
        ctx_tools,
    )
    assert bad_req.model_dump()["located_error"]["field"] == "span_evidence_id"

    # Cite pass-1 evidence -> record_requirement -> record_claim -> record_declaration -> compare
    ev_req = await build_ts.call(
        "cite",
        {
            "document_id": "DOC-SPEC",
            "locator": {"page": 1, "bbox": None},
            "quote": "rated output power of at least 2000 kW",
        },
        ctx_tools,
    )
    assert isinstance(ev_req, Evidence)
    record_evidence(ev_req)
    ok_req = await build_ts.call(
        "record_requirement",
        {
            "draft": {
                "source_kind": "spec_part2",
                "section": "26 32 15",
                "article": "2.1",
                "span_evidence_id": ev_req.evidence_id,
                "term": "rated output power",
                "parameter": "rated_output_power",
                "operator": "ge",
                "value": {"value_kind": "number", "number": 2000},
                "unit": "kW",
                "condition": {"rating_class": "ISO_ESP", "load_pct": 100, "power_factor": 0.8},
                "obligation_word": "shall",
            }
        },
        ctx_tools,
    )
    req_id = ok_req.model_dump()["requirement_id"]
    assert req_id

    ev_clm = await claims_ts.call(
        "cite",
        {
            "document_id": "DOC-SUB",
            "locator": {"page": 1, "bbox": None},
            "quote": "rated output power 2000 kW",
        },
        ctx_tools,
    )
    assert isinstance(ev_clm, Evidence)
    record_evidence(ev_clm)
    ok_clm = await claims_ts.call(
        "record_claim",
        {
            "draft": {
                "document_id": "DOC-SUB",
                "evidence_id": ev_clm.evidence_id,
                "document_type": "SD-03",
                "identity": {
                    "maker": "Caterpillar",
                    "model": "3516C",
                    "options": [],
                    "serial": None,
                },
                "parameter": "rated_output_power",
                "value": {"value_kind": "number", "number": 2000},
                "unit": "kW",
                "condition": {"rating_class": "ISO_ESP", "load_pct": 100, "power_factor": 0.8},
                "qualifier": "firm",
            }
        },
        ctx_tools,
    )
    clm_id = ok_clm.model_dump()["claim_id"]
    assert clm_id

    decl = await claims_ts.call(
        "record_declaration",
        {
            "draft": {
                "document_id": "DOC-SUB",
                "evidence_id": ev_clm.evidence_id,
                "requirement_ids": [req_id],
                "mapping_basis": "parameter_named",
            }
        },
        ctx_tools,
    )
    assert decl.model_dump()["declaration_id"]

    cmp_res = await claims_ts.call(
        "compare",
        {"requirement_id": req_id, "claim_id": clm_id},
        ctx_tools,
    )
    assert cmp_res.model_dump()["verdict_candidate"] == "compliant"

    add_res = await build_ts.call(
        "apply_addendum_op",
        {
            "op": {
                "op": "delete",
                "addendum_document_id": "DOC-SPEC",
                "evidence_id": ev_req.evidence_id,
                "target_requirement_id": req_id,
            }
        },
        ctx_tools,
    )
    assert add_res.model_dump()["queued_count"] == 1
    with pytest.raises((Exception, BudgetExhausted)):
        await claims_ts.call("read_page", {"document_id": "DOC-OTHER", "page": 1}, ctx_tools)


def test_local_safe_schemas_and_prompt_constraints() -> None:
    models = (
        RequirementDraft,
        ClaimDraft,
        DeclarationDraft,
        AddendumOp,
        LocalRequiredValue,
        LocalRequirementDraft,
        LocalClaimDraft,
    )
    for model in models:
        issues = lint_local_safe(to_local_safe(model.model_json_schema()))
        assert issues == [], f"{model.__name__} broke local-safe rules: {issues}"

    assert {
        "system",
        "atomize",
        "type_requirement",
        "addendum",
        "extract_claim",
        "identity",
        "map_declaration",
        "targeted_reread",
        "question_wording",
        "format_claim",
        "format_requirement",
    } <= set(COMPLIANCE_PROMPTS.ids())

    extract_prompt = COMPLIANCE_PROMPTS.get("extract_claim").text
    assert "NEVER shown the required target value" in extract_prompt
    question_prompt = COMPLIANCE_PROMPTS.get("question_wording").text
    assert "NEVER use CG-2 forbidden words" in question_prompt
    assert linter.check("Submittal states rated output power 2000 kW at p.1.") == []
