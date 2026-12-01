"""Unit tests for the hard BL price gate before any read (DOC3 §P.3.4, §P.5, row 7)."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from typing import Any

from amber.core.agent import BudgetHandle, budget_for
from amber.core.contract.envelope import Access, Request
from amber.core.contract.registries import ErrorCode
from amber.core.specialist import (
    BudgetCaps,
    JurisdictionView,
    ProfileView,
    RulePackView,
    RunContext,
)
from amber.specialists.bid_leveling import BidLevelingSpecialist


class _FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 11, 20, 10, 0, tzinfo=UTC)

    def today(self) -> date:
        return date(2026, 11, 20)


class _SpyNeverRead:
    def __init__(self, label: str) -> None:
        self._label = label

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(
            f"Price gate violated: {self._label}.{name} called with price_view=False"
        )


class _NoopEvents:
    def emit(self, kind: str, payload: Any, /) -> None:
        del kind, payload


def _no_price_ctx(tool: str, task: dict[str, Any]) -> RunContext:
    access = Access(roles=["viewer"], price_view=False)
    profile = ProfileView(
        id="cloud",
        hash="p-hash",
        kind="cloud",
        version=1,
        location_policy="CLOUD_ALLOWED",
        web_mode="OFFLINE_SNAPSHOT",
        max_budgets={
            "small": BudgetCaps(tools=10, tokens=10_000, wall_ms=60_000),
            "medium": BudgetCaps(tools=30, tokens=20_000, wall_ms=60_000),
        },
        handoff_gate="operator",
        max_parallel_units=3,
    )
    req = Request(
        schema_version="1.0.0",
        request_id=f"REQ-PG-{tool}",
        correlation_id="CORR-PG",
        caller="viewer",
        project_id="PRJ-1",
        package_id="SYN-P1",
        document_ids=["DOC-SPEC", "DOC-BID-A"],
        jurisdiction_profile_id="private_us_conservative",
        deployment_profile_id="cloud",
        snapshot_id="SNAP-1",
        access=access,
        task=task,
    )
    clock = _FixedClock()
    return RunContext(
        run_id=f"RUN-PG-{tool}",
        request=req,
        specialist_id="bid_leveling",
        tool=tool,
        size="small",
        mode="pipeline",
        access=access,
        scope_ids=frozenset({"SCOPE-PKG", "SCOPE-BID-A"}),
        profile=profile,
        jurisdiction=JurisdictionView(
            id="private_us_conservative",
            version="1",
            hash="jh",
            values={"bid_leveling.procurement_mode": "private"},
        ),
        rulepack=RulePackView(id="bid_leveling", version="bl-1.0.0", hash="rh", values={}),
        clock=clock,  # type: ignore[arg-type]
        budget=BudgetHandle(budget_for("small", profile.max_budgets), clock=clock),  # type: ignore[arg-type]
        llm=_SpyNeverRead("llm"),  # type: ignore[arg-type]
        docs=_SpyNeverRead("docs"),  # type: ignore[arg-type]
        findings=_SpyNeverRead("findings"),  # type: ignore[arg-type]
        store=_SpyNeverRead("store"),  # type: ignore[arg-type]
        fetch=None,
        registries=_SpyNeverRead("registries"),  # type: ignore[arg-type]
        events=_NoopEvents(),  # type: ignore[arg-type]
        blobs=_SpyNeverRead("blobs"),  # type: ignore[arg-type]
        verifier=_SpyNeverRead("verifier"),  # type: ignore[arg-type]
        follow_up_parent=None,
        depth=0,
    )


def test_price_gate_no_reads() -> None:
    spec = BidLevelingSpecialist()

    level_task = {
        "package_id": "SYN-P1",
        "bids": [
            {
                "bidder_id": "BID-A",
                "scope_id": "SCOPE-BID-A",
                "document_ids": ["DOC-BID-A"],
                "bid_date": "2026-11-15",
                "currency": "USD",
            }
        ],
        "item": {
            "item_id": "ITM-GEN",
            "equipment_class": "generator_diesel",
            "rating": {"value": "2000", "unit": "kW"},
            "quantity": 1,
            "spec_section": "26 32 13",
        },
        "ship_to_region": {"iso_3166_2": "US-GA", "country": "US"},
        "currency_basis": "USD",
    }
    ctx_lvl = _no_price_ctx("bid_leveling.level_bids", level_task)
    env_lvl = asyncio.run(spec.run("bid_leveling.level_bids", ctx_lvl.request, ctx_lvl))
    assert env_lvl.status == "blocked"
    assert env_lvl.errors
    assert env_lvl.errors[0].code == ErrorCode.SCOPE_VIOLATION
    assert env_lvl.findings == []

    draft_task = {
        "leveling_result_id": "R-LVL-1",
        "bidder_ids": ["BID-A"],
        "template_set_version": "bl-clarify-1.0",
    }
    ctx_dr = _no_price_ctx("bid_leveling.draft_clarification_pack", draft_task)
    env_dr = asyncio.run(spec.run("bid_leveling.draft_clarification_pack", ctx_dr.request, ctx_dr))
    assert env_dr.status == "blocked"
    assert env_dr.errors[0].code == ErrorCode.SCOPE_VIOLATION
    assert env_dr.findings == []
