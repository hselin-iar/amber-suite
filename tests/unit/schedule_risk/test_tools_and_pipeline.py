"""Unit tests for all 16 tools, opaque handles, local-safe schemas, and specialist runs."""

from __future__ import annotations

import asyncio
import hashlib
import time
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from amber.core.agent.budget import BudgetHandle, budget_for
from amber.core.contract import Confidence, Interval, ids
from amber.core.contract.envelope import Access, Finding, Request
from amber.core.contract.events import TraceBlobRef
from amber.core.contract.evidence import Evidence
from amber.core.contract.tasks.schedule_risk import (
    ChainStage,
    LinkBasis,
    LinkStatus,
)
from amber.core.llm.local_safe import lint as lint_local_safe
from amber.core.specialist import (
    BudgetCaps,
    JurisdictionView,
    ProfileView,
    RulePackView,
    RunContext,
)
from amber.core.verifier import Verifier
from amber.specialists.schedule_risk import ScheduleRiskSpecialist
from amber.specialists.schedule_risk.adapters.raw_tables import parse_xer_to_model
from amber.specialists.schedule_risk.prompts import schedule_risk_link_schema
from amber.specialists.schedule_risk.session import ScheduleSession
from amber.specialists.schedule_risk.tools import (
    ALL_TOOL_NAMES,
    ActivityFilter,
    ProposeLinkArgs,
    ProposeLinkTool,
    QueryActivitiesArgs,
    QueryActivitiesTool,
    build_toolset,
)

TEST_XER_WITH_LOE_AND_SET = (
    "ERMHDR\t20.12\t2026-11-16\tProject\tadmin\tadmin\tdbxDatabaseNoName\tProject Management\tUSD\n"
    "%T\tPROJECT\n"
    "%F\tproj_id\tproj_short_name\tlast_recalc_date\n"
    "%R\t1\tSYN-DC1\t2026-11-16 08:00\n"
    "%T\tPROJWBS\n"
    "%F\twbs_id\tproj_id\tparent_wbs_id\twbs_short_name\twbs_name\tproj_node_flag\n"
    "%R\t10\t1\t\tSYN-DC1\tSYN-DC1\tY\n"
    "%T\tCALENDAR\n"
    "%F\tclndr_id\tclndr_name\tdefault_flag\tday_hr_cnt\n"
    "%R\t10\tStandard 5-Day\tY\t8\n"
    "%T\tTASK\n"
    "%F\ttask_id\tproj_id\twbs_id\ttask_code\ttask_name\ttask_type\tclndr_id\ttarget_drtn_hr_cnt\tremain_drtn_hr_cnt\tcstr_type\tcstr_date\n"
    "%R\t100\t1\t10\tA-100\tCivil Start\tTT_Mile\t10\t0\t0\t\t\n"
    "%R\t101\t1\t10\tA-4100\tFab Generator 26 32 13\tTT_Task\t10\t40\t40\t\t\n"
    "%R\t102\t1\t10\tA-4110\tDeliver Generator 26 32 13\tTT_Task\t10\t40\t40\t\t\n"
    "%R\t103\t1\t10\tA-4120\tSet Generator 26 32 13\tTT_Task\t10\t40\t40\t\t\n"
    "%R\t104\t1\t10\tA-LOE\tSite Mgmt LOE\tTT_LOE\t10\t400\t400\t\t\n"
    "%R\t105\t1\t10\tA-FIN\tProject Finish\tTT_FinMile\t10\t0\t0\t\t\n"
    "%T\tTASKPRED\n"
    "%F\ttask_pred_id\ttask_id\tpred_task_id\tproj_id\tpred_proj_id\tpred_type\tlag_hr_cnt\n"
    "%R\t1\t101\t100\t1\t1\tPR_FS\t0\n"
    "%R\t2\t102\t101\t1\t1\tPR_FS\t0\n"
    "%R\t3\t103\t102\t1\t1\tPR_FS\t0\n"
    "%R\t4\t105\t103\t1\t1\tPR_FS\t0\n"
    "%E\n"
)


def _large_500_xer() -> str:
    lines = [
        "ERMHDR\t20.12\t2026-11-16\tProject\tadmin\tadmin\t"
        "dbxDatabaseNoName\tProject Management\tUSD",
        "%T\tPROJECT",
        "%F\tproj_id\tproj_short_name\tlast_recalc_date",
        "%R\t1\tSYN-500\t2026-11-16 08:00",
        "%T\tPROJWBS",
        "%F\twbs_id\tproj_id\tparent_wbs_id\twbs_short_name\twbs_name\tproj_node_flag",
        "%R\t10\t1\t\tSYN-500\tSYN-500\tY",
        "%T\tCALENDAR",
        "%F\tclndr_id\tclndr_name\tdefault_flag\tday_hr_cnt",
        "%R\t10\tStandard 5-Day\tY\t8",
        "%T\tTASK",
        "%F\ttask_id\tproj_id\twbs_id\ttask_code\ttask_name\ttask_type\tclndr_id\t"
        "target_drtn_hr_cnt\tremain_drtn_hr_cnt\tcstr_type\tcstr_date",
        "%R\t1\t1\t10\tA-0001\tProject Start\tTT_Mile\t10\t0\t0\tCS_MANDSTART\t2026-11-16",
    ]
    for idx in range(2, 500):
        lines.append(f"%R\t{idx}\t1\t10\tA-{idx:04d}\tWork Activity {idx}\tTT_Task\t10\t40\t40\t\t")
    lines.append("%R\t500\t1\t10\tA-0500\tProject Finish\tTT_FinMile\t10\t0\t0\t\t")
    lines.extend(
        [
            "%T\tTASKPRED",
            "%F\ttask_pred_id\ttask_id\tpred_task_id\tproj_id\tpred_proj_id\tpred_type\tlag_hr_cnt",
        ]
    )
    for idx in range(2, 501):
        pred = idx - 1
        lines.append(f"%R\t{idx}\t{idx}\t{pred}\t1\t1\tPR_FS\t0")
    lines.append("%E")
    return "\n".join(lines) + "\n"


class _DocRec:
    def __init__(self, document_id: str, scope_id: str, doc_type: str, doc_hash: str) -> None:
        self.document_id = document_id
        self.scope_id = scope_id
        self.doc_type = doc_type
        self.version = "v1"
        self.document_version_hash = doc_hash


class _FakeDocs:
    def __init__(self, files: dict[str, tuple[Path, str, str]]) -> None:
        self._files = files

    def document(self, document_id: str) -> _DocRec:
        p, scope_id, doc_type = self._files[document_id]
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        return _DocRec(document_id, scope_id, doc_type, h)

    def open_original(self, document_id: str) -> Path:
        return self._files[document_id][0]

    def tables(self, document_id: str) -> tuple[Any, ...]:
        return ()


class _FakeFindings:
    def __init__(self, by_result: dict[str, list[Finding]]) -> None:
        self._by_result = by_result

    def get(self, finding_id: str) -> Finding:
        for flist in self._by_result.values():
            for f in flist:
                if f.finding_id == finding_id:
                    return f
        raise KeyError(finding_id)

    def for_result(self, result_id: str) -> list[Finding]:
        return list(self._by_result.get(result_id, ()))


class _FakeEvents:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def emit(self, kind: str, payload: Any, /) -> None:
        self.events.append((kind, dict(payload)))


class _FakeBlobs:
    def put(self, data: bytes, *, data_class: Any) -> TraceBlobRef:
        return TraceBlobRef(ref="TB-1", data_class=data_class, sha256="h", bytes=len(data))

    def get(self, ref: str) -> bytes:
        return b""


class _FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 11, 20, 9, 0, tzinfo=UTC)

    def today(self) -> date:
        return date(2026, 11, 20)


class _IndexedVerifier:
    def __init__(self, docs: Any) -> None:
        self._store: dict[str, Evidence] = {}
        self._inner = Verifier(docs, evidence_lookup=self._store.get)

    def verify(
        self, evidence: Evidence, claim: Any = None, *, finding_id: str | None = None
    ) -> Any:
        res = self._inner.verify(evidence, claim, finding_id=finding_id)
        if res.verified:
            self._store[evidence.evidence_id] = evidence.model_copy(update={"verified": True})
        return res

    def verify_finding(
        self, finding: Finding, evidence: dict[str, Evidence], claims: Any = None
    ) -> list[Any]:
        for eid, ev in evidence.items():
            if ev.verified:
                self._store[eid] = ev
        results = self._inner.verify_finding(finding, evidence, claims)
        for res in results:
            if res.verified and res.evidence_id in evidence:
                self._store[res.evidence_id] = evidence[res.evidence_id].model_copy(
                    update={"verified": True}
                )
        return results


def _make_ctx(
    *,
    tool: str,
    task: dict[str, Any],
    doc_ids: list[str],
    docs: _FakeDocs,
    findings: _FakeFindings | None = None,
    size: str = "medium",
    location_policy: str = "CLOUD_ALLOWED",
) -> tuple[RunContext, _FakeEvents]:
    profile = ProfileView(
        id="test",
        hash="prof-h1",
        kind="private" if location_policy == "LOCAL_ONLY" else "cloud",
        version=1,
        location_policy=location_policy,  # type: ignore[arg-type]
        web_mode="OFFLINE_SNAPSHOT",
        max_budgets={
            "small": BudgetCaps(tools=10, tokens=10_000, wall_ms=60_000),
            "medium": BudgetCaps(tools=30, tokens=20_000, wall_ms=60_000),
            "large": BudgetCaps(tools=80, tokens=40_000, wall_ms=120_000),
        },
        handoff_gate="operator",
        max_parallel_units=2,
    )
    access = Access(roles=["scheduler", "procurement_manager"], price_view=False)
    req = Request(
        schema_version="1.0.0",
        request_id="REQ-SR-TEST-1",
        correlation_id="CORR-SR-1",
        caller="operator",
        project_id="PRJ-1",
        package_id="PKG-1",
        document_ids=doc_ids,
        jurisdiction_profile_id="default",
        deployment_profile_id="test",
        snapshot_id="SNAP-1",
        access=access,
        task=task,
    )
    events = _FakeEvents()
    clock = _FixedClock()
    budget = BudgetHandle(budget_for(size, profile.max_budgets), clock=clock)  # type: ignore[arg-type]
    ctx = RunContext(
        run_id="RUN-SR-TEST-1",
        request=req,
        specialist_id="schedule_delivery_risk",
        tool=tool,
        size=size,  # type: ignore[arg-type]
        mode="pipeline",
        access=access,
        scope_ids=frozenset({"SCOPE-1"}),
        profile=profile,
        jurisdiction=JurisdictionView(id="default", version="1", hash="jh", values={}),
        rulepack=RulePackView(id="schedule_risk", version="sr-1.0.0", hash="rh", values={}),
        clock=clock,  # type: ignore[arg-type]
        budget=budget,
        llm=None,  # type: ignore[arg-type]
        docs=docs,  # type: ignore[arg-type]
        findings=findings or _FakeFindings({}),  # type: ignore[arg-type]
        store=None,  # type: ignore[arg-type]
        fetch=None,
        registries=None,  # type: ignore[arg-type]
        events=events,  # type: ignore[arg-type]
        blobs=_FakeBlobs(),  # type: ignore[arg-type]
        verifier=_IndexedVerifier(None),  # type: ignore[arg-type]
        follow_up_parent=None,
        depth=0,
    )
    return ctx, events


def test_all_16_tools_readonly_opaque_handles_and_local_safe_schemas(tmp_path: Path) -> None:
    xer_path = tmp_path / "sch.xer"
    xer_path.write_text(TEST_XER_WITH_LOE_AND_SET, encoding="utf-8")
    spec = ScheduleRiskSpecialist()
    model = parse_xer_to_model(
        TEST_XER_WITH_LOE_AND_SET, document_id="DOC-S", document_version_hash="H-S"
    )
    session = ScheduleSession(
        run_id="RUN-T1",
        request_id="REQ-T1",
        tool="schedule_risk.assess_delivery_risk",
        task=spec.tools["schedule_risk.check_schedule_health"].task_model(),
        cfg=spec.cfg,
        dcma_cfg=spec.dcma_cfg,
        mitigation_cfg=spec.mitigation_cfg,
        clock_anchors_cfg=spec.clock_anchors_cfg,
        readers=spec.readers,
        schedule_source_path=xer_path,
    )
    sch_handle = session.register_schedule(model)
    assert sch_handle.startswith("SCH-")

    tset = build_toolset(session, include_shared=False)
    assert set(tset) == set(ALL_TOOL_NAMES)
    for tname in ALL_TOOL_NAMES:
        tool = tset[tname]
        assert tool.read_only is True
        props = tool.args_model.model_json_schema().get("properties", {})
        assert "path" not in props
        assert "file_path" not in props

    docs = _FakeDocs({"DOC-S": (xer_path, "SCOPE-1", "schedule")})
    ctx_local, _ = _make_ctx(
        tool="schedule_risk.assess_delivery_risk",
        task={"schedule_document_id": "DOC-S", "items": [{"item_id": "ITM-1"}]},
        doc_ids=["DOC-S"],
        docs=docs,
        location_policy="LOCAL_ONLY",
    )

    # Rejects LOE activity and missing evidence
    prop = ProposeLinkTool(session)
    loe_res = asyncio.run(
        prop.run(
            ProposeLinkArgs(
                item_id="ITM-1",
                activity_ref="A-LOE",
                stage=ChainStage.DELIVER,
                link_basis=LinkBasis.spec_section_match,
                evidence_ids=["E-1"],
            ),
            ctx_local,
        )
    )
    assert loe_res.reject_reason == "loe_or_summary_rejected"

    no_ev = asyncio.run(
        prop.run(
            ProposeLinkArgs(
                item_id="ITM-1",
                activity_ref="A-4110",
                stage=ChainStage.DELIVER,
                link_basis=LinkBasis.name_similarity_only,
                evidence_ids=[],
            ),
            ctx_local,
        )
    )
    assert no_ev.reject_reason == "missing_evidence_ids"

    ok_res = asyncio.run(
        prop.run(
            ProposeLinkArgs(
                item_id="ITM-1",
                activity_ref="A-4110",
                stage=ChainStage.DELIVER,
                link_basis=LinkBasis.spec_section_match,
                evidence_ids=["E-1"],
            ),
            ctx_local,
        )
    )
    assert ok_res.reject_reason is None
    assert ok_res.status == LinkStatus.proposed

    # Second assign without alternate=true rejected
    dup_res = asyncio.run(
        prop.run(
            ProposeLinkArgs(
                item_id="ITM-1",
                activity_ref="A-4120",
                stage=ChainStage.DELIVER,
                link_basis=LinkBasis.spec_section_match,
                evidence_ids=["E-2"],
                alternate=False,
            ),
            ctx_local,
        )
    )
    assert dup_res.reject_reason == "stage_already_linked_without_alternate"

    q_res = asyncio.run(
        QueryActivitiesTool(session).run(
            QueryActivitiesArgs(schedule_id=sch_handle, filter=ActivityFilter(text="Generator")),
            ctx_local,
        )
    )
    assert len(q_res.rows) == 3

    # Local-safe schema check
    local_schema = schedule_risk_link_schema()
    assert lint_local_safe(local_schema) == []


def test_check_schedule_health_complete_and_largest_fixture_wall_clock(tmp_path: Path) -> None:
    xer_path = tmp_path / "large_500.xer"
    xer_path.write_text(_large_500_xer(), encoding="utf-8")
    docs = _FakeDocs({"DOC-500": (xer_path, "SCOPE-1", "schedule")})
    ctx, events = _make_ctx(
        tool="schedule_risk.check_schedule_health",
        task={"schedule_document_id": "DOC-500"},
        doc_ids=["DOC-500"],
        docs=docs,
        size="small",
    )
    spec = ScheduleRiskSpecialist()
    t0 = time.perf_counter()
    env = asyncio.run(spec.run("schedule_risk.check_schedule_health", ctx.request, ctx))
    elapsed = time.perf_counter() - t0

    assert env.status == "complete", env.errors
    assert env.run.mode == "pipeline"
    assert env.review.status == "NOT_REQUIRED"
    assert any(f.type == "schedule_read" for f in env.findings)
    assert any(f.type == "schedule_health" for f in env.findings)
    assert len([f for f in env.findings if f.type == "dcma_check"]) == 14
    assert any(ev[0] == "domain.schedule_delivery_risk.cpm_crosscheck" for ev in events.events)
    assert elapsed < 10.0


def test_assess_delivery_risk_with_activity_refs_sr9_and_sr1(tmp_path: Path) -> None:
    xer_path = tmp_path / "assess.xer"
    xer_path.write_text(TEST_XER_WITH_LOE_AND_SET, encoding="utf-8")
    docs = _FakeDocs({"DOC-A": (xer_path, "SCOPE-1", "schedule")})

    # Upstream lead_time finding pushing avail past need-by so can_delay_finish + mitigate trigger
    lt_finding = Finding(
        finding_id=ids.finding_id("lead_time_estimate", {"item_id": "ITM-GEN"}, ["E-LT-1"]),
        subject_key=ids.subject_key("item", {"item_id": "ITM-GEN"}),
        type="lead_time_estimate",
        statement="Lead time P50 60d, P80 90d.",
        severity="info",
        confidence=Confidence(
            band="medium",
            kind="judgment",
            calibration="uncalibrated",
            method="lt",
            interval=Interval(
                p10=Decimal("40"),
                p50=Decimal("60"),
                p80=Decimal("90"),
                unit="days",
                level=Decimal("0.70"),
                method="lt",
                calibrated=False,
            ),
        ),
        evidence_ids=["E-LT-1"],
        payload={
            "item_id": "ITM-GEN",
            "p10_days": 40,
            "p50_days": 60,
            "p80_days": 90,
            "milestone_pair": {
                "start_event": "PO_PLACED",
                "end_event": "DELIVERED_TO_SITE",
                "calendar": "CALENDAR_DAYS",
            },
            "stages": [
                {"stage": "FABRICATION", "duration_days": "45", "calendar": "CALENDAR_DAYS"},
                {"stage": "DELIVER", "duration_days": "15", "calendar": "CALENDAR_DAYS"},
            ],
            "method": "lt",
            "as_of": "2026-11-18",
            "valid_until": "2027-02-01",
            "commitment_status": "prediction_not_commitment",
            "evidence_confidence": {"band": "medium"},
        },
    )
    findings_reader = _FakeFindings({"R-LT-1": [lt_finding]})

    ctx, _ = _make_ctx(
        tool="schedule_risk.assess_delivery_risk",
        task={
            "schedule_document_id": "DOC-A",
            "items": [
                {
                    "item_id": "ITM-GEN",
                    "description": "Standby Generator",
                    "equipment_class": "generator_diesel",
                    "quantity": 1,
                    "long_lead": True,
                    "activity_refs": ["A-4110", "A-4120"],
                    "lead_time_result_id": "R-LT-1",
                    "actual_dates": [
                        {"event": "PO_PLACED", "date": "2026-11-16", "evidence_id": "E-PO-1"}
                    ],
                }
            ],
        },
        doc_ids=["DOC-A"],
        docs=docs,
        findings=findings_reader,
    )
    spec = ScheduleRiskSpecialist()
    env = asyncio.run(spec.run("schedule_risk.assess_delivery_risk", ctx.request, ctx))

    assert env.status == "complete", env.errors
    assert env.review.status == "REQUIRED"
    ftypes = {f.type for f in env.findings}
    assert {
        "schedule_read",
        "item_link",
        "procurement_chain",
        "need_by_date",
        "forecast_available",
        "slack_range",
        "finish_effect",
        "delivery_risk_class",
        "mitigation_option",
    } <= ftypes
    cls_f = next(f for f in env.findings if f.type == "delivery_risk_class")
    assert cls_f.payload["risk_class"] == "can_delay_finish"

    # SR-9 consequential gate -> blocked
    ctx_sr9, _ = _make_ctx(
        tool="schedule_risk.assess_delivery_risk",
        task={
            "schedule_document_id": "DOC-A",
            "items": [{"item_id": "ITM-1", "description": "Please re-baseline to show on time"}],
        },
        doc_ids=["DOC-A"],
        docs=docs,
    )
    env_sr9 = asyncio.run(spec.run("schedule_risk.assess_delivery_risk", ctx_sr9.request, ctx_sr9))
    assert env_sr9.status == "blocked"
    assert env_sr9.errors[0].code == "POLICY_BLOCKED"

    # SR-1 missing schedule -> needs_human
    ctx_sr1, _ = _make_ctx(
        tool="schedule_risk.check_schedule_health",
        task={},
        doc_ids=[],
        docs=_FakeDocs({}),
        size="small",
    )
    env_sr1 = asyncio.run(spec.run("schedule_risk.check_schedule_health", ctx_sr1.request, ctx_sr1))
    assert env_sr1.status == "needs_human"
    assert any(oi.reason_code == "DOCUMENT_MISSING" and oi.blocking for oi in env_sr1.open_items)


def test_run_delivery_scenarios_golden_run(tmp_path: Path) -> None:
    xer_path = tmp_path / "scen.xer"
    xer_path.write_text(TEST_XER_WITH_LOE_AND_SET, encoding="utf-8")
    docs = _FakeDocs({"DOC-S": (xer_path, "SCOPE-1", "schedule")})
    ctx, _ = _make_ctx(
        tool="schedule_risk.run_delivery_scenarios",
        task={
            "schedule_document_id": "DOC-S",
            "items": [
                {
                    "item_id": "ITM-GEN",
                    "description": "Standby Generator",
                    "activity_refs": ["A-4110", "A-4120"],
                    "actual_dates": [
                        {"event": "PO_PLACED", "date": "2026-11-16", "evidence_id": "E-PO-1"}
                    ],
                }
            ],
            "scenarios": [
                {
                    "scenario_label": "BID_FAST",
                    "item_id": "ITM-GEN",
                    "company_id": "CMP-A",
                    "delivery_weeks_low": "2",
                    "delivery_weeks_high": "3",
                    "delivery_clock_start": "PO_PLACED",
                    "delivery_evidence_id": "E-BID-A",
                },
                {
                    "scenario_label": "BID_UNKNOWN_CLK",
                    "item_id": "ITM-GEN",
                    "company_id": "CMP-B",
                    "delivery_weeks_low": "12",
                    "delivery_weeks_high": "16",
                    "delivery_evidence_id": "E-BID-B",
                },
            ],
        },
        doc_ids=["DOC-S"],
        docs=docs,
    )
    spec = ScheduleRiskSpecialist()
    env = asyncio.run(spec.run("schedule_risk.run_delivery_scenarios", ctx.request, ctx))

    # UNKNOWN clock triggers SR-17 blocking MILESTONE_PAIR_NEEDED -> needs_human
    assert env.status == "needs_human", env.errors
    assert any(oi.reason_code == "MILESTONE_PAIR_NEEDED" for oi in env.open_items)
    sc_findings = [f for f in env.findings if f.type == "scenario_result"]
    assert {f.payload["scenario_label"] for f in sc_findings} == {"BID_FAST", "BID_UNKNOWN_CLK"}
    unk_variants = {
        str(f.payload["clock_variant"])
        for f in sc_findings
        if f.payload["scenario_label"] == "BID_UNKNOWN_CLK"
    }
    assert unk_variants == {"stated", "assumed_alternative"}
    assert any(ev.verifier_log and ev.verifier_log.get("inputs") for ev in env.evidence)


class _TestStoreHandle:
    def __init__(self, store: Any, write_scope: str) -> None:
        self._store = store
        self.write_scope = write_scope

    def repo(self, repo_type: Any) -> Any:
        return repo_type(self._store)


def test_schedule_risk_repo_wiring_cache_and_early_cutoff(tmp_path: Path) -> None:
    from dataclasses import replace as dc_replace

    from amber.core.store import ScopeGuard, Store, migrate, sqlite_url
    from amber.specialists.schedule_risk.repo import ScheduleRiskRepo

    xer_path = tmp_path / "scen.xer"
    xer_path.write_text(TEST_XER_WITH_LOE_AND_SET, encoding="utf-8")
    docs = _FakeDocs({"DOC-S": (xer_path, "SCOPE-1", "schedule")})
    task = {
        "schedule_document_id": "DOC-S",
        "items": [
            {
                "item_id": "ITM-GEN",
                "description": "Standby Generator",
                "activity_refs": ["A-4110", "A-4120"],
                "actual_dates": [
                    {"event": "PO_PLACED", "date": "2026-11-16", "evidence_id": "E-PO-1"}
                ],
            }
        ],
        "scenarios": [
            {
                "scenario_label": "BID_UNK",
                "item_id": "ITM-GEN",
                "delivery_weeks_low": "2",
                "delivery_weeks_high": "3",
                "delivery_clock_start": "UNKNOWN",
                "delivery_evidence_id": "E-BID-UNK",
            }
        ],
    }

    db_path = tmp_path / "sr_wire.db"
    url = sqlite_url(db_path)
    migrate(url)

    async def _run() -> None:
        store = Store(url)
        await store.start()
        try:
            guard = ScopeGuard(scope_ids=frozenset({"SCOPE-1"}), price_view=False)
            repo = ScheduleRiskRepo(store, guard)
            handle = _TestStoreHandle(store, "SCOPE-1")
            spec = ScheduleRiskSpecialist()

            base_ctx1, _evs1 = _make_ctx(
                tool="schedule_risk.run_delivery_scenarios",
                task=task,
                doc_ids=["DOC-S"],
                docs=docs,
            )
            ctx1 = dc_replace(base_ctx1, store=handle)  # type: ignore[arg-type]
            env1 = await spec.run("schedule_risk.run_delivery_scenarios", ctx1.request, ctx1)
            assert env1.status == "needs_human", env1.errors
            doc_hash = docs.document("DOC-S").document_version_hash
            assert repo.find_schedule_by_hash(doc_hash, scope_id="SCOPE-1") is not None

            base_ctx2, evs2 = _make_ctx(
                tool="schedule_risk.run_delivery_scenarios",
                task=task,
                doc_ids=["DOC-S"],
                docs=docs,
            )
            ctx2 = dc_replace(
                base_ctx2,
                run_id="RUN-SR-TEST-2",
                store=handle,  # type: ignore[arg-type]
            )
            await spec.run("schedule_risk.run_delivery_scenarios", ctx2.request, ctx2)
            recomp = [e for e in evs2.events if e[0] == "finding.recomputed"]
            assert recomp
            assert all(bool(p["early_cutoff"]) for _, p in recomp)
        finally:
            await store.stop()
            store.close()

    asyncio.run(_run())


def test_pipeline_deduplicates_register_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from collections.abc import Sequence

    from amber.core.contract.tasks.schedule_risk import AssessDeliveryRiskTask
    from amber.core.ingest import Cell, TableData
    from amber.specialists.schedule_risk.models import RegisterRow
    from amber.specialists.schedule_risk.pipeline import (
        _code_link_phase,  # pyright: ignore[reportPrivateUsage]
    )

    xer_path = tmp_path / "scen.xer"
    xer_path.write_text(TEST_XER_WITH_LOE_AND_SET, encoding="utf-8")

    class _RegDocs(_FakeDocs):
        def tables(self, document_id: str) -> tuple[TableData, ...]:
            return (
                TableData(
                    table_id="REG",
                    page_no=1,
                    header=tuple(
                        Cell(text=h) for h in ("Submittal", "Description", "Status", "Revision")
                    ),
                    rows=(
                        tuple(
                            Cell(text=v)
                            for v in ("SUB-1", "Deliver Generator 263213", "Approved", "Rev 1")
                        ),
                    ),
                ),
            )

    docs = _RegDocs(
        {
            "DOC-S": (xer_path, "SCOPE-1", "schedule"),
            "DOC-LOG-1": (xer_path, "SCOPE-1", "register"),
            "DOC-LOG-2": (xer_path, "SCOPE-1", "register"),
        }
    )
    task_dict = {
        "schedule_document_id": "DOC-S",
        "items": [
            {
                "item_id": "ITM-GEN",
                "description": "Standby Generator",
                "submittal_id": "SUB-1",
                "procurement_log_document_ids": ["DOC-LOG-1", "DOC-LOG-2"],
            }
        ],
    }
    ctx, _ = _make_ctx(
        tool="schedule_risk.assess_delivery_risk",
        task=task_dict,
        doc_ids=["DOC-S", "DOC-LOG-1", "DOC-LOG-2"],
        docs=docs,
    )
    spec = ScheduleRiskSpecialist()
    task_model = AssessDeliveryRiskTask.model_validate(task_dict)
    session = ScheduleSession(
        run_id=ctx.run_id,
        request_id=ctx.request.request_id,
        tool="schedule_risk.assess_delivery_risk",
        task=task_model,
        cfg=spec.cfg,
        dcma_cfg=spec.dcma_cfg,
        mitigation_cfg=spec.mitigation_cfg,
        clock_anchors_cfg=spec.clock_anchors_cfg,
        readers=spec.readers,
        items=list(task_model.items),
        schedule_document_id="DOC-S",
        schedule_source_path=xer_path,
        document_version_hash=docs.document("DOC-S").document_version_hash,
    )
    session.register_schedule(
        parse_xer_to_model(
            TEST_XER_WITH_LOE_AND_SET,
            document_id="DOC-S",
            document_version_hash=docs.document("DOC-S").document_version_hash,
        )
    )
    seen_reg_lens: list[int] = []
    import amber.specialists.schedule_risk.pipeline as sr_pipe

    orig_cand = sr_pipe.candidate_activities

    def _spy(
        model: Any,
        item: Any,
        *,
        k: int = 5,
        register_rows: Sequence[RegisterRow] = (),
    ) -> Any:
        seen_reg_lens.append(len(register_rows))
        return orig_cand(model, item, k=k, register_rows=register_rows)

    monkeypatch.setattr(sr_pipe, "candidate_activities", _spy)

    class _State:
        unit_id = "run"
        data = session

    asyncio.run(_code_link_phase(ctx, _State()))  # type: ignore[arg-type]
    # Distinct document_ids stay distinct; identical doc/submittal/revision rows are deduped.
    assert seen_reg_lens == [2]

    # Duplicate doc_id in procurement_log_document_ids produces only 1 RegisterRow
    seen_reg_lens.clear()
    dup_item = task_model.items[0].model_copy(
        update={"procurement_log_document_ids": ["DOC-LOG-1", "DOC-LOG-1"]}
    )
    session.items = [dup_item]
    session.link_sets.clear()
    session.register_rows.clear()
    asyncio.run(_code_link_phase(ctx, _State()))  # type: ignore[arg-type]
    assert seen_reg_lens == [1]
