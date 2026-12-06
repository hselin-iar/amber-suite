"""Private-mode integration tests for schedule_delivery_risk (DOC4 B10, DOC3 §P.11).

Verifies:
- network-off run across all 5 dev cases produces bit-identical code finding hashes to cloud;
- MODEL_UNAVAILABLE keeps check_schedule_health usable while agentic LLM runs fail safely without
  falling back to cloud endpoints.
"""

from __future__ import annotations

import asyncio
import dataclasses
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from amber.core.agent.loop import AgentLoop, register_agentic_runner
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.deployment import (
    EvalCaseResult,
    EvalHardwareProfile,
    EvalItemResult,
    EvalModelEntryView,
    EvalRunManifest,
    LatencySample,
)
from amber.core.specialist import BudgetCaps, ProfileView
from amber.core.store import output_hash
from amber.core.wiring import CONFIG_ROOT
from amber.deployment.compare import EvalRun, outcome_digest, parity_rules
from amber.deployment.config import load_rulepack
from amber.deployment.steps.compare_runs import compute as compare_runs_compute
from amber.specialists.schedule_risk import ScheduleRiskSpecialist
from tests.conftest import NetworkBlockedError
from tests.integration.schedule_risk.replays import SR_SCENARIOS, build_context
from tests.unit.llm.fake_openai import FakeOpenAIServer
from tests.unit.llm.helpers import make_gateway, standard_models

PARITY_CASES = (
    "assess_no_impact",
    "assess_can_delay_mitigated",
    "assess_unlinked_needs_human",
    "scenarios_with_clock",
    "assess_large_with_sra",
)
CODE_FINDING_TYPES = frozenset(
    {
        "schedule_read",
        "schedule_health",
        "dcma_check",
        "procurement_check",
        "need_by_date",
        "delivery_risk_class",
        "item_unlinked",
        "logic_cycle",
        "scenario_result",
        "finish_effect",
        "risk_analysis",
    }
)


def _assert_network_blocked() -> None:
    s = socket.socket()
    try:
        with pytest.raises(NetworkBlockedError):
            s.connect(("1.2.3.4", 443))
    finally:
        s.close()


def _private_profile() -> ProfileView:
    caps = BudgetCaps(tools=100, tokens=200_000, wall_ms=200_000)
    return ProfileView(
        id="private",
        hash="c" * 64,
        kind="private",
        version=1,
        location_policy="LOCAL_ONLY",
        web_mode="OFFLINE_SNAPSHOT_ONLY",
        max_budgets={"small": caps, "medium": caps, "large": caps},
        handoff_gate="operator",
        max_parallel_units=2,
    )


@pytest.mark.parametrize("case_name", PARITY_CASES)
def test_private_network_off_code_findings_bit_identical_to_cloud(
    case_name: str,
    tmp_path: Path,
) -> None:
    _assert_network_blocked()
    scenario = SR_SCENARIOS[case_name]
    spec = ScheduleRiskSpecialist()

    ctx_cloud, _ = build_context(scenario, mode="pipeline", llm=None, work_dir=tmp_path / "cloud")
    env_cloud = asyncio.run(spec.run(scenario.tool, ctx_cloud.request, ctx_cloud))

    ctx_raw, _ = build_context(scenario, mode="pipeline", llm=None, work_dir=tmp_path / "priv")
    ctx_priv = dataclasses.replace(ctx_raw, profile=_private_profile())
    env_priv = asyncio.run(spec.run(scenario.tool, ctx_priv.request, ctx_priv))

    assert env_priv.status == env_cloud.status, (env_priv.errors, env_cloud.errors)

    def _code_hashes(env: Any) -> dict[tuple[str, str], str]:
        return {
            (f.type, f.subject_key): output_hash(f)
            for f in env.findings
            if f.type in CODE_FINDING_TYPES
        }

    hashes_priv = _code_hashes(env_priv)
    assert hashes_priv
    assert hashes_priv == _code_hashes(env_cloud)


def test_private_model_unavailable_keeps_check_schedule_health(
    tmp_path: Path,
) -> None:
    _assert_network_blocked()
    register_agentic_runner(AgentLoop)
    spec = ScheduleRiskSpecialist()
    server = FakeOpenAIServer()
    server.down_hosts.add("llm:8080")
    gateway, _ = make_gateway(standard_models(), "private", server)

    # 1) check_schedule_health is code-only -> still completes even with dead LOCAL endpoint
    base_scen = SR_SCENARIOS["assess_no_impact"]
    health_ctx_raw, _ = build_context(
        dataclasses.replace(
            base_scen,
            name="priv_health_down",
            tool="schedule_risk.check_schedule_health",
            task={"schedule_document_id": base_scen.task["schedule_document_id"]},
        ),
        mode="pipeline",
        llm=gateway,
        work_dir=tmp_path / "health",
    )
    health_ctx = dataclasses.replace(health_ctx_raw, profile=_private_profile())
    env_health = asyncio.run(
        spec.run("schedule_risk.check_schedule_health", health_ctx.request, health_ctx)
    )
    assert env_health.status == "complete", env_health.errors
    assert any(f.type == "schedule_health" for f in env_health.findings)

    # 2) Agentic assess_delivery_risk with down local model raises MODEL_UNAVAILABLE (no cloud)
    ag_ctx_raw, _ = build_context(
        base_scen,
        mode="agentic",
        llm=gateway,
        work_dir=tmp_path / "ag_down",
    )
    ag_ctx = dataclasses.replace(ag_ctx_raw, profile=_private_profile())
    env_ag = asyncio.run(spec.run(base_scen.tool, ag_ctx.request, ag_ctx))
    assert any(e.code == ErrorCode.MODEL_UNAVAILABLE for e in env_ag.errors)
    assert server.hosts == ["llm:8080"]


def test_sr_compare_runs_aligns_five_dev_cases_on_subject_key(tmp_path: Path) -> None:
    """B10: feed cloud vs private network-off runs across all 5 dev scenarios into
    `deployment.compare_runs` aligned on `subject_key` with zero dangerous-error regressions."""
    spec = ScheduleRiskSpecialist()
    base_cases: list[EvalCaseResult] = []
    cand_cases: list[EvalCaseResult] = []
    case_set_hash = "sha256:" + "a" * 64
    prof_cloud = "sha256:" + "1" * 64
    prof_priv = "sha256:" + "2" * 64
    latency = LatencySample(per_llm_call_ms=[10], specialist_run_ms=30, end_to_end_ms=40)
    now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    expected_total = 0

    for case_idx, case_name in enumerate(PARITY_CASES, 1):
        scenario = SR_SCENARIOS[case_name]
        ctx_cloud, _ = build_context(
            scenario, mode="pipeline", llm=None, work_dir=tmp_path / f"c_{case_idx}"
        )
        env_cloud = asyncio.run(spec.run(scenario.tool, ctx_cloud.request, ctx_cloud))
        ctx_raw, _ = build_context(
            scenario, mode="pipeline", llm=None, work_dir=tmp_path / f"p_{case_idx}"
        )
        ctx_priv = dataclasses.replace(ctx_raw, profile=_private_profile())
        env_priv = asyncio.run(spec.run(scenario.tool, ctx_priv.request, ctx_priv))
        c_findings = [f for f in env_cloud.findings if f.type in CODE_FINDING_TYPES]
        p_findings = [f for f in env_priv.findings if f.type in CODE_FINDING_TYPES]
        assert c_findings
        assert len(c_findings) == len(p_findings)
        expected_total += len(c_findings)
        base_items = [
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
            for f in c_findings
        ]
        cand_items = [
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
            for f in p_findings
        ]
        cid = f"SYN-SR-{case_idx:02d}"
        for r in (1, 2, 3):
            base_cases.append(
                EvalCaseResult(
                    eval_run_id="EVAL-SR-CLOUD",
                    case_id=cid,
                    specialist="schedule_delivery_risk",
                    repeat=r,
                    case_answerable=True,
                    status=env_cloud.status,
                    abstained=False,
                    run_id=f"RUN-SR-C-{case_idx}-{r}",
                    correlation_id=f"COR-SR-C-{case_idx}-{r}",
                    profile_hash=prof_cloud,
                    prompt_version="sr_assess@v1",
                    rule_pack_version="sr-0.1.0",
                    mode="pipeline",
                    items=base_items,
                    latency=latency,
                )
            )
            cand_cases.append(
                EvalCaseResult(
                    eval_run_id="EVAL-SR-PRIV",
                    case_id=cid,
                    specialist="schedule_delivery_risk",
                    repeat=r,
                    case_answerable=True,
                    status=env_priv.status,
                    abstained=False,
                    run_id=f"RUN-SR-P-{case_idx}-{r}",
                    correlation_id=f"COR-SR-P-{case_idx}-{r}",
                    profile_hash=prof_priv,
                    prompt_version="sr_assess_local@v1",
                    rule_pack_version="sr-0.1.0",
                    mode="pipeline",
                    items=cand_items,
                    latency=latency,
                )
            )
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
    rules = parity_rules(load_rulepack(CONFIG_ROOT / "rulepacks" / "deployment.yaml"))
    comp = compare_runs_compute(
        EvalRun(
            manifest=EvalRunManifest(
                eval_run_id="EVAL-SR-CLOUD",
                case_set_hash=case_set_hash,
                protocol_hash=None,
                profile_hash=prof_cloud,
                models=cloud_models,
                hardware=None,
                n_cases=len(PARITY_CASES),
                repeats=3,
                specialists=["schedule_delivery_risk"],
                created_at=now,
            ),
            cases=tuple(base_cases),
            manifest_sha256="sha256:" + "b" * 64,
            cases_sha256="sha256:" + "b" * 64,
        ),
        EvalRun(
            manifest=EvalRunManifest(
                eval_run_id="EVAL-SR-PRIV",
                case_set_hash=case_set_hash,
                protocol_hash=None,
                profile_hash=prof_priv,
                models=priv_models,
                hardware=EvalHardwareProfile(gpu="SYN-GPU", vram_mb=24576),
                n_cases=len(PARITY_CASES),
                repeats=3,
                specialists=["schedule_delivery_risk"],
                created_at=now,
            ),
            cases=tuple(cand_cases),
            manifest_sha256="sha256:" + "c" * 64,
            cases_sha256="sha256:" + "c" * 64,
        ),
        case_set_hash=case_set_hash,
        comparison_kind="cloud_vs_private",
        specialists=["schedule_delivery_risk"],
        latency_scopes=["per_specialist_run"],
        resamples=200,
        rules=rules,
    )
    assert len(comp.aligned["schedule_delivery_risk"]) == expected_total
    assert comp.flags is not None
    assert comp.flags.pd20_specialists == []
    assert comp.flags.gaps == []
