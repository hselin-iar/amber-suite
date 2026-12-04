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
from pathlib import Path
from typing import Any

import pytest

from amber.core.agent.loop import AgentLoop, register_agentic_runner
from amber.core.contract.registries import ErrorCode
from amber.core.specialist import BudgetCaps, ProfileView
from amber.core.store import output_hash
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
