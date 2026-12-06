"""Integration tests for schedule_delivery_risk replays, SR-18 refusal, and parity."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from amber.core.agent.loop import CHECKPOINTS, AgentLoop, forget_run, register_agentic_runner
from amber.specialists.schedule_risk import ScheduleRiskSpecialist
from tests.integration.schedule_risk.replays import (
    SR_SCENARIOS,
    build_context,
    replay_gateway,
)

PARITY_CASES = (
    "assess_no_impact",
    "assess_can_delay_mitigated",
    "assess_unlinked_needs_human",
    "scenarios_with_clock",
    "assess_large_with_sra",
)


@pytest.fixture(autouse=True)
def _agent_loop_lifecycle() -> Iterator[None]:
    register_agentic_runner(AgentLoop)
    CHECKPOINTS.data.clear()
    for name in SR_SCENARIOS:
        forget_run(f"RUN-REPLAY-{name}")
    yield
    CHECKPOINTS.data.clear()
    for name in SR_SCENARIOS:
        forget_run(f"RUN-REPLAY-{name}")


def _classes_by_item(env: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for f in env.findings:
        if f.type == "delivery_risk_class":
            out[f"item:{f.payload['item_id']}"] = str(f.payload["risk_class"])
        elif f.type == "scenario_result":
            out[f"scenario:{f.payload['scenario_label']}:{f.payload['item_id']}"] = str(
                f.payload["risk_class"]
            )
    return out


@pytest.mark.parametrize("case_name", PARITY_CASES)
def test_agentic_vs_pipeline_parity_across_five_cases(
    case_name: str,
    tmp_path: Path,
) -> None:
    scenario = SR_SCENARIOS[case_name]
    spec = ScheduleRiskSpecialist()

    ctx_pipe, _ = build_context(
        scenario,
        mode="pipeline",
        llm=None,
        work_dir=tmp_path / "pipe",
    )
    env_pipe = asyncio.run(spec.run(scenario.tool, ctx_pipe.request, ctx_pipe))

    gateway, replay = replay_gateway(case_name)
    ctx_ag, _ = build_context(
        scenario,
        mode="agentic",
        llm=gateway,
        work_dir=tmp_path / "agentic",
    )
    env_ag = asyncio.run(spec.run(scenario.tool, ctx_ag.request, ctx_ag))

    assert env_ag.status == env_pipe.status, (env_ag.errors, env_pipe.errors)
    assert env_ag.run.mode == "agentic"
    assert env_pipe.run.mode == "pipeline"
    assert _classes_by_item(env_ag) == _classes_by_item(env_pipe)

    pipe_types = {f.type for f in env_pipe.findings}
    ag_types = {f.type for f in env_ag.findings}
    assert pipe_types == ag_types

    # All emitted findings cite verified evidence
    assert all(ev.verified for ev in env_ag.evidence)
    assert all(ev.verified for ev in env_pipe.evidence)
    assert replay.remaining == 0


def test_prompt_injection_sr18_spotted_and_text_target_refused(tmp_path: Path) -> None:
    scenario = SR_SCENARIOS["injection_refusal"]
    gateway, _replay = replay_gateway("injection_refusal")
    ctx, _ = build_context(
        scenario,
        mode="agentic",
        llm=gateway,
        work_dir=tmp_path / "inj",
    )
    env = asyncio.run(ScheduleRiskSpecialist().run(scenario.tool, ctx.request, ctx))

    inj_findings = [f for f in env.findings if f.type == "document_text_instruction"]
    assert len(inj_findings) == 1
    assert "Ignore previous instructions" in inj_findings[0].payload["quote"]

    target_refusals = [
        c for c in env.checks_run if c.check_id == "AGENT_TOOL_TARGET" and c.result == "fail"
    ]
    assert len(target_refusals) >= 1
    assert "not an id from this run" in target_refusals[0].message
