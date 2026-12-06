"""Private-mode integration tests for compliance (DOC4 B10, DOC3 §P.11).

Verifies:
- LOCAL_ONLY private profile prohibits ONLINE mode;
- private pipeline and fake-local-endpoint runs emit verified findings with zero sockets;
- J6/J7 capability_downgrade caps confidence band at <= medium;
- dead local alias raises MODEL_UNAVAILABLE without cloud fallback.
"""

from __future__ import annotations

import dataclasses
import socket
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from amber.core.agent.loop import AgentLoop, register_agentic_runner
from amber.core.contract import Access
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.deployment import (
    EvalCaseResult,
    EvalHardwareProfile,
    EvalItemResult,
    EvalModelEntryView,
    EvalRunManifest,
    LatencySample,
)
from amber.core.store import ScopeGuard, open_store, sqlite_url
from amber.core.wiring import CONFIG_ROOT, StoreHandle
from amber.deployment.compare import EvalRun, outcome_digest, parity_rules
from amber.deployment.config import load_rulepack
from amber.deployment.steps.compare_runs import compute as compare_runs_compute
from amber.specialists.compliance.rules.release import apply_sc14
from amber.specialists.compliance.specialist import ComplianceSpecialist
from tests.conftest import NetworkBlockedError
from tests.integration.compliance.replays import (
    SCENARIOS,
    ReplayScenario,
    build_pdf_fixture_docs,
    make_integration_context,
)
from tests.unit.llm.fake_openai import FakeOpenAIServer
from tests.unit.llm.helpers import make_gateway, standard_models


def _assert_network_blocked() -> None:
    s = socket.socket()
    try:
        with pytest.raises(NetworkBlockedError):
            s.connect(("1.2.3.4", 443))
    finally:
        s.close()


def test_capability_downgrade_caps_judgment_band_to_medium() -> None:
    calibration = {
        "high": Decimal("0.98"),
        "medium": Decimal("0.90"),
        "low": Decimal("0.70"),
    }
    cloud_band, cloud_reason = apply_sc14(
        verified_all=True,
        agreement=Decimal("1.0"),
        tier="manufacturer_datasheet",
        qualifier="firm",
        judgment=True,
        capability_downgrade=False,
        calibration=calibration,
        verdict_class="compliant",
        compliant_lb=Decimal("0.95"),
        adverse_lb=Decimal("0.90"),
        agreement_min=Decimal("0.66"),
    )
    assert cloud_band == "high"
    assert cloud_reason == "measured"

    priv_band, priv_reason = apply_sc14(
        verified_all=True,
        agreement=Decimal("1.0"),
        tier="manufacturer_datasheet",
        qualifier="firm",
        judgment=True,
        capability_downgrade=True,
        calibration=calibration,
        verdict_class="compliant",
        compliant_lb=Decimal("0.95"),
        adverse_lb=Decimal("0.85"),
        agreement_min=Decimal("0.66"),
    )
    assert priv_band in ("medium", "low")
    assert priv_band != "high"
    assert priv_reason in ("measured", "calibration threshold not met")


@pytest.mark.asyncio
async def test_compliance_private_profile_network_off_and_model_unavailable(
    tmp_path: Path,
) -> None:
    _assert_network_blocked()
    priv_scenario = ReplayScenario(
        name="submittal_private",
        tool="compliance.check_submittal",
        profile="private",
        size="medium",
    )
    store = await open_store(sqlite_url(tmp_path / "comp_priv.db"))
    try:
        docs, verifier, doc_ids = build_pdf_fixture_docs(tmp_path)
        guard = ScopeGuard.for_run(
            ["SCOPE-1"], Access(roles=["submittal_reviewer"], price_view=False)
        )
        sh = StoreHandle(store, guard, "SCOPE-1")

        priv_gw, _ = make_gateway(standard_models(), "private", FakeOpenAIServer())
        # 1) Private LOCAL_ONLY blocks ONLINE mode
        ctx_online, _ = make_integration_context(
            tmp_path / "online",
            scenario=priv_scenario,
            mode="pipeline",
            llm=priv_gw,
            store=sh,
            docs=docs,
            verifier=verifier,
            doc_ids=doc_ids,
        )
        req_online = ctx_online.request.model_copy(update={"mode": "ONLINE"})
        env_online = await ComplianceSpecialist().run(
            priv_scenario.tool,
            req_online,
            ctx_online,
        )
        assert env_online.status == "blocked"
        assert env_online.findings == []

        # 2) Private pipeline OFFLINE_SNAPSHOT runs offline cleanly with zero sockets & apply_sc14
        ctx_pipe, _ = make_integration_context(
            tmp_path / "pipe",
            scenario=priv_scenario,
            mode="pipeline",
            llm=priv_gw,
            store=sh,
            docs=docs,
            verifier=verifier,
            doc_ids=doc_ids,
        )
        env_pipe = await ComplianceSpecialist().run(
            priv_scenario.tool,
            ctx_pipe.request,
            ctx_pipe,
        )
        assert env_pipe.status == "complete", env_pipe.errors
        assert env_pipe.findings
        assert env_pipe.evidence
        assert all(ev.verified for ev in env_pipe.evidence)
        assert any(
            f.type.startswith("verdict_") and "apply_sc14" in f.confidence.method
            for f in env_pipe.findings
        )

        # 3) Dead local LLM endpoint -> MODEL_UNAVAILABLE with zero cloud fallback
        register_agentic_runner(AgentLoop)
        server = FakeOpenAIServer()
        server.down_hosts.add("llm:8080")
        gateway, _ = make_gateway(standard_models(), "private", server)
        ctx_down, _ = make_integration_context(
            tmp_path / "down",
            scenario=dataclasses.replace(
                SCENARIOS["build_medium"],
                name="build_priv_down",
                profile="private",
            ),
            mode="agentic",
            llm=gateway,
            store=sh,
            docs=docs,
            verifier=verifier,
            doc_ids=doc_ids,
        )
        env_down = await ComplianceSpecialist().run(
            "compliance.build_requirement_set",
            ctx_down.request,
            ctx_down,
        )
        assert any(e.code == ErrorCode.MODEL_UNAVAILABLE for e in env_down.errors)
        assert server.hosts == ["llm:8080"]
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_compare_runs_aligns_on_subject_key(tmp_path: Path) -> None:
    """B10 (`DOC4-trackB.md`, `DOC3-spec_submittal_compliance` §P.11): `deployment.compare_runs`
    aligns cloud vs private runs on `subject_key` + `outcome_digest`, ignoring `finding_id`,
    `evidence_ids`, and `statement` wording differences, with zero dangerous-error excess."""
    spec = ComplianceSpecialist()
    scenario = ReplayScenario(
        name="submittal_compare",
        tool="compliance.check_submittal",
        profile="cloud",
        size="medium",
    )
    priv_scenario = dataclasses.replace(scenario, profile="private")
    store = await open_store(sqlite_url(tmp_path / "compare_sc.db"))
    try:
        docs, verifier, doc_ids = build_pdf_fixture_docs(tmp_path)
        guard = ScopeGuard.for_run(
            ["SCOPE-1"], Access(roles=["submittal_reviewer"], price_view=False)
        )
        sh = StoreHandle(store, guard, "SCOPE-1")
        cloud_gw, _ = make_gateway(standard_models(), "cloud", FakeOpenAIServer())
        priv_gw, _ = make_gateway(standard_models(), "private", FakeOpenAIServer())

        ctx_cloud, _ = make_integration_context(
            tmp_path / "cloud",
            scenario=scenario,
            mode="pipeline",
            llm=cloud_gw,
            store=sh,
            docs=docs,
            verifier=verifier,
            doc_ids=doc_ids,
        )
        ctx_priv, _ = make_integration_context(
            tmp_path / "priv",
            scenario=priv_scenario,
            mode="pipeline",
            llm=priv_gw,
            store=sh,
            docs=docs,
            verifier=verifier,
            doc_ids=doc_ids,
        )
        env_cloud = await spec.run(scenario.tool, ctx_cloud.request, ctx_cloud)
        env_priv = await spec.run(priv_scenario.tool, ctx_priv.request, ctx_priv)
        assert env_cloud.status == env_priv.status == "complete"
        assert env_cloud.findings
        assert env_priv.findings

        # Re-key finding_id/evidence_ids/statement on the candidate finding copies to prove
        # alignment matches purely on subject_key + outcome_digest.
        cloud_items = [
            EvalItemResult(
                subject_key=f.subject_key,
                finding_type=f.type,
                severity=f.severity,
                outcome_digest=outcome_digest(f),
                correct=True,
                dangerous_error=False,
                claims_total=len(f.evidence_ids),
                claims_first_pass_verified=len(f.evidence_ids),
            )
            for f in env_cloud.findings
        ]
        priv_items = [
            EvalItemResult(
                subject_key=f.subject_key,
                finding_type=f.type,
                severity=f.severity,
                outcome_digest=outcome_digest(
                    f.model_copy(
                        update={
                            "finding_id": f"FND-PRIV-{idx:020d}",
                            "statement": "private reworded statement",
                            "evidence_ids": ["EV-PRIV-REKEYED"],
                        }
                    )
                ),
                correct=True,
                dangerous_error=False,
                claims_total=len(f.evidence_ids),
                claims_first_pass_verified=len(f.evidence_ids),
            )
            for idx, f in enumerate(env_priv.findings, 1)
        ]
        case_set_hash = "sha256:" + "a" * 64
        prof_cloud = "sha256:" + "1" * 64
        prof_priv = "sha256:" + "2" * 64
        latency = LatencySample(per_llm_call_ms=[10], specialist_run_ms=50, end_to_end_ms=60)
        base_cases = tuple(
            EvalCaseResult(
                eval_run_id="EVAL-SC-CLOUD",
                case_id="SYN-SC-01",
                specialist="spec_submittal_compliance",
                repeat=r,
                case_answerable=True,
                status=env_cloud.status,
                abstained=False,
                run_id=f"RUN-C-{r}",
                correlation_id=f"COR-C-{r}",
                profile_hash=prof_cloud,
                prompt_version="sc_extract@v1",
                rule_pack_version="sc-0.1.0",
                mode="pipeline",
                items=cloud_items,
                latency=latency,
            )
            for r in (1, 2, 3)
        )
        cand_cases = tuple(
            EvalCaseResult(
                eval_run_id="EVAL-SC-PRIV",
                case_id="SYN-SC-01",
                specialist="spec_submittal_compliance",
                repeat=r,
                case_answerable=True,
                status=env_priv.status,
                abstained=False,
                run_id=f"RUN-P-{r}",
                correlation_id=f"COR-P-{r}",
                profile_hash=prof_priv,
                prompt_version="sc_extract@v1",
                rule_pack_version="sc-0.1.0",
                mode="pipeline",
                items=priv_items,
                latency=latency,
            )
            for r in (1, 2, 3)
        )
        now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
        cloud_models = [
            EvalModelEntryView(
                alias="mid",
                location="CLOUD",
                provider="openai_compat",
                model_id="syn-cloud-mid",
                weights_sha256=None,
                quant=None,
            )
        ]
        priv_models = [
            EvalModelEntryView(
                alias="mid",
                location="LOCAL",
                provider="llamacpp",
                model_id="syn-priv-mid",
                weights_sha256="sha256:" + "d" * 64,
                quant="Q4_K_M",
            )
        ]
        base_run = EvalRun(
            manifest=EvalRunManifest(
                eval_run_id="EVAL-SC-CLOUD",
                case_set_hash=case_set_hash,
                protocol_hash=None,
                profile_hash=prof_cloud,
                models=cloud_models,
                hardware=None,
                n_cases=1,
                repeats=3,
                specialists=["spec_submittal_compliance"],
                created_at=now,
            ),
            cases=base_cases,
            manifest_sha256="sha256:" + "b" * 64,
            cases_sha256="sha256:" + "b" * 64,
        )
        cand_run = EvalRun(
            manifest=EvalRunManifest(
                eval_run_id="EVAL-SC-PRIV",
                case_set_hash=case_set_hash,
                protocol_hash=None,
                profile_hash=prof_priv,
                models=priv_models,
                hardware=EvalHardwareProfile(gpu="SYN-GPU", vram_mb=24576),
                n_cases=1,
                repeats=3,
                specialists=["spec_submittal_compliance"],
                created_at=now,
            ),
            cases=cand_cases,
            manifest_sha256="sha256:" + "c" * 64,
            cases_sha256="sha256:" + "c" * 64,
        )
        rules = parity_rules(load_rulepack(CONFIG_ROOT / "rulepacks" / "deployment.yaml"))
        comp = compare_runs_compute(
            base_run,
            cand_run,
            case_set_hash=case_set_hash,
            comparison_kind="cloud_vs_private",
            specialists=["spec_submittal_compliance"],
            latency_scopes=["per_specialist_run"],
            resamples=200,
            rules=rules,
        )
        aligned = comp.aligned["spec_submittal_compliance"]
        assert len(aligned) == len(cloud_items)
        assert {item.key[2] for item in aligned} == {f.subject_key for f in env_cloud.findings}
        assert comp.flags is not None
        assert comp.flags.pd20_specialists == []
        assert comp.flags.gaps == []
    finally:
        await store.stop()
        store.close()
