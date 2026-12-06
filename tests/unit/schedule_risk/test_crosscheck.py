"""Unit tests for MPXJ CPM cross-check and P6 non-default option fallback (E-6, §P.13 row 13)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

from amber.core.contract.base import StrictModel
from amber.core.contract.envelope import Access, Request
from amber.core.contract.tasks.schedule_risk import (
    LagCalendar,
    ProgressedMode,
    TotalFloatMode,
)
from amber.core.specialist import (
    BudgetCaps,
    JurisdictionView,
    ProfileView,
    RulePackView,
    RunContext,
)
from amber.specialists.schedule_risk.adapters.mpxj_scheduler import cross_check_schedule
from amber.specialists.schedule_risk.adapters.raw_tables import parse_xer_to_model
from amber.specialists.schedule_risk.adapters.registry import ScheduleReaderRegistry
from amber.specialists.schedule_risk.config import (
    load_clock_anchors,
    load_dcma_config,
    load_mitigation_table,
    load_rulepack,
)
from amber.specialists.schedule_risk.domain.cpm import run_cpm
from amber.specialists.schedule_risk.ids import computation_id
from amber.specialists.schedule_risk.models import CpmResult, ScheduleModel
from amber.specialists.schedule_risk.session import ScheduleSession
from amber.specialists.schedule_risk.tools import CrossCheckCpmArgs, CrossCheckCpmTool
from tests.unit.schedule_risk.test_sr_adapters import MINIMAL_XER


class _DummyClock:
    def now(self) -> datetime:
        return datetime(2026, 11, 20, 8, 0)

    def today(self) -> date:
        return date(2026, 11, 20)


class _RecordingEvents:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def emit(self, kind: str, payload: Any, /) -> None:
        self.events.append((kind, dict(payload)))


class _DummyBudget:
    caps = BudgetCaps(tools=30, tokens=10_000, wall_ms=60_000)
    parent = None

    def charge(self, *, tools: int = 0, tokens: int = 0, cost: Any = None) -> None:
        del tools, tokens, cost


class _DummyTask(StrictModel):
    schedule_document_id: str | None = None


def _make_session_and_ctx(
    tmp_path: Path, model: ScheduleModel
) -> tuple[ScheduleSession, RunContext, _RecordingEvents]:
    root = Path(__file__).resolve().parents[3] / "config"
    xer_path = tmp_path / "test.xer"
    xer_path.write_text(MINIMAL_XER, encoding="utf-8")
    events = _RecordingEvents()
    access = Access(roles=["scheduler"], price_view=False)
    req = Request(
        schema_version="1.0.0",
        request_id="REQ-CC-1",
        correlation_id="CORR-CC-1",
        caller="operator",
        project_id="PRJ-1",
        package_id="PKG-1",
        document_ids=["DOC-1"],
        jurisdiction_profile_id="default",
        deployment_profile_id="local",
        snapshot_id="SNAP-1",
        access=access,
        task={},
    )
    profile = ProfileView(
        id="local",
        hash="h1",
        kind="private",
        version=1,
        location_policy="LOCAL_ONLY",
        web_mode="OFFLINE_SNAPSHOT",
        max_budgets={
            "small": BudgetCaps(tools=10, tokens=5000, wall_ms=30_000),
            "medium": BudgetCaps(tools=30, tokens=10000, wall_ms=60_000),
            "large": BudgetCaps(tools=80, tokens=20000, wall_ms=120_000),
        },
        handoff_gate="operator",
        max_parallel_units=2,
    )
    ctx = RunContext(
        run_id="RUN-CC-1",
        request=req,
        specialist_id="schedule_delivery_risk",
        tool="schedule_risk.check_schedule_health",
        size="small",
        mode="pipeline",
        access=access,
        scope_ids=frozenset({"SCOPE-1"}),
        profile=profile,
        jurisdiction=JurisdictionView(id="default", version="1", hash="jh", values={}),
        rulepack=RulePackView(id="schedule_risk", version="sr-1.0.0", hash="rh", values={}),
        clock=_DummyClock(),  # type: ignore[arg-type]
        budget=_DummyBudget(),  # type: ignore[arg-type]
        llm=None,  # type: ignore[arg-type]
        docs=None,  # type: ignore[arg-type]
        findings=None,  # type: ignore[arg-type]
        store=None,  # type: ignore[arg-type]
        fetch=None,
        registries=None,  # type: ignore[arg-type]
        events=events,  # type: ignore[arg-type]
        blobs=None,  # type: ignore[arg-type]
        verifier=None,  # type: ignore[arg-type]
        follow_up_parent=None,
        depth=0,
    )
    session = ScheduleSession(
        run_id="RUN-CC-1",
        request_id="REQ-CC-1",
        tool="schedule_risk.check_schedule_health",
        task=_DummyTask(),
        cfg=load_rulepack(root / "rulepacks" / "schedule_risk.yaml"),
        dcma_cfg=load_dcma_config(root / "schedule_risk" / "dcma_pam_200_1.yaml"),
        mitigation_cfg=load_mitigation_table(root / "schedule_risk" / "mitigation_table.yaml"),
        clock_anchors_cfg=load_clock_anchors(root / "schedule_risk" / "clock_anchors.yaml"),
        readers=ScheduleReaderRegistry(),
        schedule_source_path=xer_path,
    )
    session.register_schedule(model)
    return session, ctx, events


def test_crosscheck_default_options_and_single_domain_event(tmp_path: Path) -> None:
    model = parse_xer_to_model(
        MINIMAL_XER,
        document_id="DOC-1",
        document_version_hash="H-1",
    )
    our_cpm = run_cpm(model)
    session, ctx, events = _make_session_and_ctx(tmp_path, model)
    cpm_handle = session.register_cpm(our_cpm, is_base=True)

    called = {"n": 0}

    def _fake_mpxj_scheduler(_path: Path, m: ScheduleModel) -> CpmResult:
        called["n"] += 1
        return CpmResult(
            computation_id=computation_id("REF", m.schedule_version_id, "mpxj"),
            engine="mpxj_primavera",
            es=dict(our_cpm.es),
            ef=dict(our_cpm.ef),
            ls=dict(our_cpm.ls),
            lf=dict(our_cpm.lf),
            total_float_wd=dict(our_cpm.total_float_wd),
            finish_date=our_cpm.finish_date,
            finish_ref=our_cpm.finish_ref,
            driving_paths={},
            options={"reference": "mpxj_primavera"},
            overrides=(),
        )

    tool = CrossCheckCpmTool(session, scheduler_fn=_fake_mpxj_scheduler)
    res1 = asyncio.run(tool.run(CrossCheckCpmArgs(cpm_run_ref=cpm_handle), ctx))
    res2 = asyncio.run(tool.run(CrossCheckCpmArgs(cpm_run_ref=cpm_handle), ctx))

    assert called["n"] == 2
    assert res1.reference == "mpxj_primavera"
    assert res1.max_abs_diff_working_days == 0
    assert res1.flagged is False
    domain_events = [
        e for e in events.events if e[0] == "domain.schedule_delivery_risk.cpm_crosscheck"
    ]
    assert len(domain_events) == 1
    assert domain_events[0][1]["computation_id"] == our_cpm.computation_id
    assert res2.reference == "mpxj_primavera"


def test_crosscheck_nondefault_falls_back_to_file_dates(tmp_path: Path) -> None:
    base_model = parse_xer_to_model(
        MINIMAL_XER,
        document_id="DOC-1",
        document_version_hash="H-2",
    )
    nondefault = replace(
        base_model,
        progressed_mode=ProgressedMode.progress_override,
        lag_calendar=LagCalendar.predecessor,
        total_float_mode=TotalFloatMode.start,
        activities={
            ref: replace(act, file_es=date(2026, 11, 16), file_ef=date(2026, 11, 20))
            for ref, act in base_model.activities.items()
        },
    )

    scheduler_invoked = {"yes": False}

    def _should_not_run(_path: Path, _m: ScheduleModel) -> CpmResult:
        scheduler_invoked["yes"] = True
        raise AssertionError("MPXJ scheduler must not run for non-default P6 options (E-6)")

    xer_path = tmp_path / "nondefault.xer"
    xer_path.write_text(MINIMAL_XER, encoding="utf-8")
    cc = cross_check_schedule(nondefault, source_path=xer_path, scheduler_fn=_should_not_run)

    assert scheduler_invoked["yes"] is False
    assert cc.reference == "file_dates"
    assert cc.cpm is not None
    assert cc.cpm.options["reference"] == "file_dates"
