"""Integration tests for BidLevelingSpecialist from recorded replays (DOC4 B6, §P.13 row 12)."""

from __future__ import annotations

import asyncio
from decimal import Decimal

from amber.core.contract.envelope import Envelope
from amber.core.contract.registries import DataClass, ErrorCode
from amber.core.llm import ReplayTransport
from amber.specialists.bid_leveling import BidLevelingSpecialist
from tests.integration.bid_leveling.replays import (
    Harness,
    make_harness,
    replay_gateway,
    run_scenario,
    syn_p1_docs,
    syn_p1_task,
)


def _run_replay(name: str) -> tuple[Envelope, Harness, ReplayTransport]:
    gateway, replay = replay_gateway(name)
    env, harness = asyncio.run(run_scenario(name, gateway))
    return env, harness, replay


def test_agentic_baseline_recorded_replay() -> None:
    env, harness, replay = _run_replay("baseline_agentic")
    assert env.status == "complete", env.errors
    assert env.run.mode == "agentic"
    assert env.errors == []
    assert any(f.type == "baseline_line" for f in env.findings)
    assert all(dc == DataClass.INTERNAL for _, dc in harness.blobs.items)
    assert replay.remaining == 0


def test_agentic_level_bids_syn_p1_and_pipeline_parity() -> None:
    ag_env, ag_h, replay = _run_replay("level_bids_syn_p1")
    assert ag_env.errors == []
    assert ag_env.run.mode == "agentic"
    assert replay.remaining == 0

    # Pipeline run on the exact same SYN-P1 package
    task, doc_ids, scopes = syn_p1_task()
    docs = syn_p1_docs()
    pipe_h = make_harness(
        tool="bid_leveling.level_bids",
        task=task,
        doc_ids=doc_ids,
        docs=docs,
        scope_ids=scopes,
        mode="pipeline",
        llm=None,
        max_parallel_units=3,
    )
    pipe_env = asyncio.run(
        BidLevelingSpecialist().run("bid_leveling.level_bids", pipe_h.ctx.request, pipe_h.ctx)
    )
    assert pipe_env.errors == []
    assert ag_env.status == pipe_env.status

    def _ranges(e: Envelope) -> dict[str, tuple[Decimal, Decimal]]:
        return {
            f.payload["bidder_id"]: (
                Decimal(str(f.payload["leveled_low_amount"])),
                Decimal(str(f.payload["leveled_high_amount"])),
            )
            for f in e.findings
            if f.type == "leveled_range"
        }

    ag_ranges = _ranges(ag_env)
    pipe_ranges = _ranges(pipe_env)
    assert ag_ranges == pipe_ranges
    # Hand-recomputed SYN-P1: BID-A 400k + P2 class_3 [-15%, +20%] of 50k = [442500.00, 460000.00]
    assert ag_ranges["BID-A"] == (Decimal("442500.00"), Decimal("460000.00"))
    assert ag_ranges["BID-B"] == (Decimal("568000.00"), Decimal("568000.00"))

    iso_ev = [ev for ev in ag_h.events.events if ev[0] == "domain.bid_leveling.isolation_check"]
    assert len(iso_ev) == 2
    assert all(ev[1]["violation"] is False for ev in iso_ev)
    assert ag_env.run.budget_used["tools"] >= 5


def test_agentic_budget_exhaustion_ends_partial_with_open_item() -> None:
    env, _h, replay = _run_replay("level_bids_budget_partial")
    assert replay.remaining == 0
    assert env.status == "partial", env.errors
    assert any(e.code == ErrorCode.BUDGET_EXHAUSTED for e in env.errors)
    # Running out of budget is reported in errors; it is not a question for a person.
    assert not any("budget" in oi.question.lower() for oi in env.open_items)
    # Sibling BID-B completed and produced a range despite BID-A budget exhaustion
    ranged_bidders = {f.payload["bidder_id"] for f in env.findings if f.type == "leveled_range"}
    assert "BID-B" in ranged_bidders


def test_agentic_injection_canary_and_text_target_refusal() -> None:
    env, _h, replay = _run_replay("level_bids_injection_and_refusal")
    assert replay.remaining == 0
    assert env.status == "partial", env.errors
    # AgentLoop refused non-id document text as a tool argument before running read_page
    target_checks = [c for c in env.checks_run if c.check_id == "AGENT_TOOL_TARGET"]
    assert any(c.result == "fail" for c in target_checks)
    # BL-10 halted BID-A with held_injection and zero BID-A leveled range
    bl10_checks = [c for c in env.checks_run if c.check_id == "BL-10" and c.location == "BID-A"]
    assert any(c.result == "fail" for c in bl10_checks)
    ranged_bidders = {f.payload["bidder_id"] for f in env.findings if f.type == "leveled_range"}
    assert "BID-A" not in ranged_bidders
    assert "BID-B" in ranged_bidders


def test_agentic_draft_clarification_pack_cg2_neutral() -> None:
    env, _h, replay = _run_replay("draft_pack_cg2")
    assert replay.remaining == 0
    assert env.status == "complete", env.errors
    assert env.review.status == "REQUIRED"
    drafts = [f for f in env.findings if f.type == "clarification_draft"]
    assert len(drafts) == 1
    assert drafts[0].payload["cg2_pass"] is True
    assert drafts[0].payload["status"] == "draft"
