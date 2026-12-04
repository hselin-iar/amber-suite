"""Eval runner for the reviewer families (DOC3-reviewer_challenger §P.10, §P.13 row 15).

Loaded with `--plugin tests.integration.reviewer.rv_eval_plugin`:
`uv run --frozen python -m amber.eval run --split dev --specialist reviewer_challenger
--plugin tests.integration.reviewer.rv_eval_plugin --repeats 1`.

There is no production `RunWiring` yet (A8 gap), so this runner wires the real reviewer shell the
way the integration harnesses do: the case's seeded findings and evidence in a findings store,
the case PDFs as page text (pypdf), the V1-V2 verifier over that text, and a gateway whose model
endpoint answers 503. Code-lane outcomes (RC-1 `missing_evidence`, RC-4 one side uncited, the
consistency code lane) are real; every model-lane item ends without a model answer, so the dev
scorecard measures the plumbing and the code lane until the BYOK bake-off (row 18) supplies a
model. Answer keys come from the cases, never from this runner.
"""

from __future__ import annotations

import io
from dataclasses import replace
from typing import Any, cast

import httpx
import pypdf

from amber.core.contract.envelope import Request
from amber.core.contract.evidence import Evidence
from amber.core.contract.finding import Finding
from amber.eval.ablations import AblationUnsupported, RunConfig
from amber.eval.harness import RunOutput, register_runner
from amber.eval.results import LatencySample
from amber.generator.case import Case
from amber.specialists.reviewer import ReviewerSpecialist
from tests.fakes import FakeEventSink
from tests.integration.reviewer.rv_harness import SCOPE_A
from tests.integration.reviewer.rv_model_harness import (
    EvidenceFindings,
    MixedVerifier,
    PagedDocs,
    gateway_over,
    make_ctx,
)

SPECIALIST = "reviewer_challenger"


def _pages(case: Case) -> dict[str, tuple[str, list[str]]]:
    out: dict[str, tuple[str, list[str]]] = {}
    for doc in case.documents:
        reader = pypdf.PdfReader(io.BytesIO(doc.content))
        out[doc.document_id] = (
            SCOPE_A,
            [" ".join((p.extract_text() or "").split()) for p in reader.pages],
        )
    return out


def _findings(case: Case) -> EvidenceFindings:
    store = EvidenceFindings()
    for raw in case.request["seed_evidence"]:
        ev = Evidence.model_validate(raw)
        store.cited[ev.evidence_id] = (SCOPE_A, ev)
    for raw in case.request["seed_findings"]:
        store.add(Finding.model_validate(raw), SCOPE_A)
    return store


def _unavailable(_: httpx.Request) -> httpx.Response:
    return httpx.Response(503, json={"error": {"message": "no model in the dev eval runner"}})


async def reviewer_runner(case: Case, config: RunConfig, repeat: int) -> RunOutput:
    if config.flags or config.profile != "cloud":
        raise AblationUnsupported(f"reviewer dev runner supports A0/A9 only, not {config.ablation}")
    findings = _findings(case)
    llm = gateway_over(httpx.MockTransport(_unavailable), "cloud")
    sink = FakeEventSink()
    ctx = make_ctx(
        findings, dict(case.request["task"]), tool=case.tool, mode=config.mode, llm=llm, sink=sink
    )
    docs = PagedDocs(findings.scopes, _pages(case))
    request: Request = ctx.request.model_copy(
        update={"document_ids": [d.document_id for d in case.documents]}
    )
    ctx = replace(ctx, docs=docs, verifier=cast(Any, MixedVerifier(docs)), request=request)
    env = await ReviewerSpecialist().run(case.tool, request, ctx)
    return RunOutput(
        envelope=env,
        latency=LatencySample(per_llm_call_ms=[], specialist_run_ms=env.run.duration_ms),
    )


register_runner(SPECIALIST, reviewer_runner)
