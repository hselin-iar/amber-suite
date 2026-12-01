"""Compliance specialist end-to-end integration, replay, and parity tests (DOC4 B4)."""

from __future__ import annotations

from pathlib import Path

import pytest

from amber.core.contract import Access
from amber.core.contract.envelope import Envelope
from amber.core.llm import LLMGateway, load_models
from amber.core.store import ScopeGuard, open_store, sqlite_url
from amber.core.wiring import CONFIG_ROOT, StoreHandle
from amber.specialists.compliance.models import RuleEffect
from amber.specialists.compliance.rules.verdict import validate_effect
from amber.specialists.compliance.specialist import ComplianceSpecialist
from tests.integration.compliance.replays import (
    SCENARIOS,
    build_pdf_fixture_docs,
    make_integration_context,
    replay_gateway,
)


@pytest.mark.asyncio
async def test_recorded_replay_loop_medium_submittal_and_real_pdfs(tmp_path: Path) -> None:
    """Recorded LLM replay + real reportlab PDF ingest/verifier + SQLite WAL store."""
    scenario = SCENARIOS["submittal_medium"]
    gateway, replay = replay_gateway("submittal_medium")
    store = await open_store(sqlite_url(tmp_path / "comp_int.db"))
    try:
        docs, verifier, doc_ids = build_pdf_fixture_docs(tmp_path)
        guard = ScopeGuard.for_run(
            ["SCOPE-1"], Access(roles=["submittal_reviewer"], price_view=False)
        )
        sh = StoreHandle(store, guard, "SCOPE-1")
        ctx, sink = make_integration_context(
            tmp_path,
            scenario=scenario,
            mode="agentic",
            llm=gateway,
            store=sh,
            docs=docs,
            verifier=verifier,
            doc_ids=doc_ids,
        )
        env = await ComplianceSpecialist().run(scenario.tool, ctx.request, ctx)
        assert env.status == "complete", env.errors
        assert env.run.mode == "agentic"
        assert replay.remaining == 0
        assert len(env.findings) >= 1
        assert all(ev.verified for ev in env.evidence)
        assert not any(c.check_id == "VERIFIER" and c.result == "fail" for c in env.checks_run)
        tool_calls = [e for e in sink.events if e.kind == "tool.call"]
        llm_calls = [e for e in sink.events if e.kind == "llm.call"]
        assert len(tool_calls) == 6
        assert len(llm_calls) == 10
        Envelope.model_validate(env.model_dump(mode="json"))
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_recorded_replay_build_and_small_candidate_fixture(tmp_path: Path) -> None:
    """Build + small candidate runs produce valid Envelopes with zero unverified evidence."""
    for name in ("build_medium", "candidate_small"):
        scenario = SCENARIOS[name]
        gateway, replay = replay_gateway(name)
        store = await open_store(sqlite_url(tmp_path / f"{name}.db"))
        try:
            docs, verifier, doc_ids = build_pdf_fixture_docs(tmp_path / name)
            guard = ScopeGuard.for_run(
                ["SCOPE-1"], Access(roles=["submittal_reviewer"], price_view=False)
            )
            sh = StoreHandle(store, guard, "SCOPE-1")
            ctx, _sink = make_integration_context(
                tmp_path / name,
                scenario=scenario,
                mode="agentic",
                llm=gateway,
                store=sh,
                docs=docs,
                verifier=verifier,
                doc_ids=doc_ids,
            )
            env = await ComplianceSpecialist().run(scenario.tool, ctx.request, ctx)
            assert env.status == "complete", env.errors
            assert replay.remaining == 0
            assert env.findings
            assert all(ev.verified for ev in env.evidence)
            Envelope.model_validate(env.model_dump(mode="json"))
        finally:
            await store.stop()
            store.close()


@pytest.mark.asyncio
async def test_parity_subject_keys(tmp_path: Path) -> None:
    """Agentic (recorded replay) vs deterministic PipelineRunner yield identical subject_keys."""
    scenario = SCENARIOS["submittal_medium"]
    gateway_ag, _replay = replay_gateway("submittal_medium")
    gateway_pipe = LLMGateway(load_models(CONFIG_ROOT / "models.yaml"), "cloud")

    store_ag = await open_store(sqlite_url(tmp_path / "ag.db"))
    store_pipe = await open_store(sqlite_url(tmp_path / "pipe.db"))
    try:
        docs_ag, ver_ag, ids_ag = build_pdf_fixture_docs(tmp_path / "ag_docs")
        docs_pipe, ver_pipe, ids_pipe = build_pdf_fixture_docs(tmp_path / "pipe_docs")
        guard = ScopeGuard.for_run(
            ["SCOPE-1"], Access(roles=["submittal_reviewer"], price_view=False)
        )

        ctx_ag, _ = make_integration_context(
            tmp_path / "ag_ctx",
            scenario=scenario,
            mode="agentic",
            llm=gateway_ag,
            store=StoreHandle(store_ag, guard, "SCOPE-1"),
            docs=docs_ag,
            verifier=ver_ag,
            doc_ids=ids_ag,
        )
        ctx_pipe, _ = make_integration_context(
            tmp_path / "pipe_ctx",
            scenario=scenario,
            mode="pipeline",
            llm=gateway_pipe,
            store=StoreHandle(store_pipe, guard, "SCOPE-1"),
            docs=docs_pipe,
            verifier=ver_pipe,
            doc_ids=ids_pipe,
        )
        env_ag = await ComplianceSpecialist().run(scenario.tool, ctx_ag.request, ctx_ag)
        env_pipe = await ComplianceSpecialist().run(scenario.tool, ctx_pipe.request, ctx_pipe)

        assert env_ag.status == env_pipe.status == "complete"
        assert {f.subject_key for f in env_ag.findings} == {
            f.subject_key for f in env_pipe.findings
        }
        assert {f.type for f in env_ag.findings} == {f.type for f in env_pipe.findings}
    finally:
        await store_ag.stop()
        store_ag.close()
        await store_pipe.stop()
        store_pipe.close()


def test_no_rule_or_prompt_can_raise_verdict() -> None:
    """Rules strictly enforce monotone downgrade; prompts withhold required values and verdicts."""
    bad_upgrade = RuleEffect(rule_id="SC-TEST", verdict_overrides={"PK-1": "compliant"})
    with pytest.raises(ValueError, match="may not raise"):
        validate_effect(bad_upgrade, {"PK-1": "deviation_undisclosed"})
