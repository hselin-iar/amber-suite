"""Strict allowlisted upstream readers for schedule delivery risk (DOC3 §P.5)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any, cast

from amber.core.contract import MilestoneEvent
from amber.core.contract.finding import Finding
from amber.core.contract.tasks.schedule_risk import ChainStage
from amber.specialists.schedule_risk.models import (
    ComplianceView,
    ExpiryNotice,
    LeadTimeStage,
    LeadTimeView,
    MilestonePairView,
    PrequalView,
    RegisterRow,
)

__all__ = [
    "COMPLIANCE_ALLOWLIST",
    "LT_ALLOWLIST",
    "PREQUAL_EXPIRY_ALLOWLIST",
    "PREQUAL_SCREEN_ALLOWLIST",
    "extract_register_row",
    "parse_compliance_view",
    "parse_lead_time_views",
    "parse_prequal_view",
]

LT_ALLOWLIST = frozenset(
    {
        "scenario_quote_id",
        "p10_days",
        "p50_days",
        "p80_days",
        "milestone_pair",
        "calendar",
        "stages",
        "drivers",
        "method",
        "as_of",
        "valid_until",
        "evidence_confidence",
        "commitment_status",
        "needed_by_date",
        "item_id",
        "class_key",
    }
)

COMPLIANCE_ALLOWLIST = frozenset(
    {
        "submittal_id",
        "submittal_revision",
        "item_id",
        "open_blocking",
        "open_review",
        "by_verdict",
        "review_due_date",
        "long_lead",
        "result_id",
    }
)

PREQUAL_SCREEN_ALLOWLIST = frozenset({"screen_result", "valid_until", "company_id"})
PREQUAL_EXPIRY_ALLOWLIST = frozenset(
    {"criterion_id", "expires_on", "milestone_label", "milestone_date", "hard"}
)


def _to_date(val: Any) -> date | None:
    if val is None:
        return None
    if isinstance(val, date):
        return val
    return date.fromisoformat(str(val)[:10])


def _stage_enum(name: Any) -> ChainStage | None:
    text = str(name or "").strip().upper()
    alias = {
        "SUBMITTAL_PREPARATION": ChainStage.SUBMITTAL_PREP,
        "SUBMITTAL_PREP": ChainStage.SUBMITTAL_PREP,
        "SUBMITTAL_REVIEW": ChainStage.SUBMITTAL_REVIEW,
        "APPROVAL": ChainStage.APPROVAL,
        "RELEASE_PO": ChainStage.RELEASE_PO,
        "PO_RELEASE": ChainStage.RELEASE_PO,
        "FABRICATION": ChainStage.FABRICATION,
        "MANUFACTURING": ChainStage.FABRICATION,
        "FAT": ChainStage.FAT,
        "FACTORY_ACCEPTANCE_TEST": ChainStage.FAT,
        "SHIP": ChainStage.SHIP,
        "SHIPPING": ChainStage.SHIP,
        "DELIVER": ChainStage.DELIVER,
        "DELIVERY": ChainStage.DELIVER,
        "RECEIVE_INSPECT": ChainStage.RECEIVE_INSPECT,
        "SET": ChainStage.SET,
    }
    if text in alias:
        return alias[text]
    try:
        return ChainStage(text)
    except ValueError:
        return None


def parse_lead_time_views(
    result_id: str,
    findings: Sequence[Finding],
    item_id: str | None = None,
) -> list[LeadTimeView]:
    """Extract allowlisted `LeadTimeView` records from `lead_time_estimate` findings."""
    all_views: list[LeadTimeView] = []
    for f in findings:
        if f.type not in ("lead_time_estimate", "lead_time.lead_time_estimate"):
            continue
        raw = {k: v for k, v in f.payload.items() if k in LT_ALLOWLIST}
        fid_item = str(raw.get("item_id") or "")
        if item_id is not None and fid_item and fid_item != item_id:
            continue
        p50 = int(raw["p50_days"])
        p80 = int(raw["p80_days"])
        p10_raw = raw.get("p10_days")
        p10 = int(p10_raw) if p10_raw is not None else None
        mp_raw_any: Any = raw.get("milestone_pair") or {}
        mp_raw: dict[str, Any] = (
            {str(k): v for k, v in cast(Mapping[Any, Any], mp_raw_any).items()}
            if isinstance(mp_raw_any, Mapping)
            else {}
        )
        cal_kind = str(mp_raw.get("calendar") or raw.get("calendar") or "CALENDAR_DAYS")
        if cal_kind not in ("CALENDAR_DAYS", "WORKING_DAYS"):
            cal_kind = "CALENDAR_DAYS"
        start_ev = cast(MilestoneEvent, str(mp_raw.get("start_event") or "PO_PLACED"))
        end_ev = cast(MilestoneEvent, str(mp_raw.get("end_event") or "DELIVERED_TO_SITE"))
        mp = MilestonePairView(
            start_event=start_ev,
            end_event=end_ev,
            calendar=cal_kind,  # type: ignore[arg-type]
            calendar_id=(str(mp_raw["calendar_id"]) if mp_raw.get("calendar_id") else None),
        )
        stages_list: list[LeadTimeStage] = []
        raw_stages: Sequence[Any] = raw.get("stages") or ()
        for s_raw in raw_stages:
            if not isinstance(s_raw, Mapping):
                continue
            s_map = cast(Mapping[str, Any], s_raw)
            st = _stage_enum(s_map.get("stage") or s_map.get("name"))
            if st is None:
                continue
            dur = Decimal(str(s_map.get("duration_days") or s_map.get("p50_days") or "0"))
            sc = str(s_map.get("calendar") or cal_kind)
            sc_norm = "WORKING_DAYS" if sc == "WORKING_DAYS" else "CALENDAR_DAYS"
            stages_list.append(LeadTimeStage(stage=st, duration_days=dur, calendar=sc_norm))  # type: ignore[arg-type]
        conf_raw_any: Any = raw.get("evidence_confidence") or {}
        conf_band = (
            cast(Mapping[Any, Any], conf_raw_any).get("band")
            if isinstance(conf_raw_any, Mapping)
            else None
        )
        band = str(conf_band or f.confidence.band)
        if band not in ("low", "medium", "high"):
            band = "medium"
        as_of = _to_date(raw.get("as_of")) or date(2026, 1, 1)
        valid_until = _to_date(raw.get("valid_until")) or as_of
        all_views.append(
            LeadTimeView(
                result_id=result_id,
                finding_id=f.finding_id,
                item_id=fid_item or (item_id or ""),
                scenario_quote_id=raw.get("scenario_quote_id"),
                p10_days=p10,
                p50_days=p50,
                p80_days=p80,
                milestone_pair=mp,
                stages=tuple(stages_list),
                method=str(raw.get("method") or "lead_time"),
                as_of=as_of,
                valid_until=valid_until,
                evidence_confidence_band=band,  # type: ignore[arg-type]
                interval=f.confidence.interval,
                commitment_status="prediction_not_commitment",
                needed_by_date=_to_date(raw.get("needed_by_date")),
                spread_present=(p80 != p50),
            )
        )
    non_scenario = [v for v in all_views if v.scenario_quote_id is None]
    return non_scenario if non_scenario else all_views


def parse_compliance_view(
    result_id: str,
    findings: Sequence[Finding],
    item_id: str | None = None,
) -> ComplianceView | None:
    """Extract allowlisted `ComplianceView` from `submittal_summary` findings."""
    for f in findings:
        if f.type not in ("submittal_summary", "compliance.submittal_summary"):
            continue
        raw = {k: v for k, v in f.payload.items() if k in COMPLIANCE_ALLOWLIST}
        if item_id is not None and raw.get("item_id") not in (None, item_id):
            continue
        verdicts_any: Any = raw.get("by_verdict") or {}
        verdicts: dict[str, int] = (
            {str(k): int(str(v)) for k, v in cast(Mapping[Any, Any], verdicts_any).items()}
            if isinstance(verdicts_any, Mapping)
            else {}
        )
        return ComplianceView(
            result_id=str(raw.get("result_id") or result_id),
            submittal_id=raw.get("submittal_id"),
            submittal_revision=raw.get("submittal_revision"),
            item_id=raw.get("item_id") or item_id,
            open_blocking=int(raw.get("open_blocking", 0)),
            open_review=int(raw.get("open_review", 0)),
            by_verdict=verdicts,
            review_due_date=_to_date(raw.get("review_due_date")),
            long_lead=bool(raw.get("long_lead", False)),
        )
    return None


def parse_prequal_view(
    company_id: str,
    findings: Sequence[Finding],
) -> PrequalView | None:
    """Extract allowlisted `PrequalView` from prequal screen & expiry notice findings."""
    screen_payload: dict[str, Any] | None = None
    screen_fid: str = ""
    notices: list[ExpiryNotice] = []
    for f in findings:
        if f.type in ("vendor_screen_summary", "prequal.vendor_screen_summary"):
            filtered = {k: v for k, v in f.payload.items() if k in PREQUAL_SCREEN_ALLOWLIST}
            if filtered.get("company_id", company_id) == company_id:
                screen_payload = filtered
                screen_fid = f.finding_id
        elif f.type in ("expiry_before_milestone", "prequal.expiry_before_milestone"):
            filtered = {k: v for k, v in f.payload.items() if k in PREQUAL_EXPIRY_ALLOWLIST}
            exp = _to_date(filtered.get("expires_on"))
            mdate = _to_date(filtered.get("milestone_date"))
            if exp is not None and mdate is not None:
                notices.append(
                    ExpiryNotice(
                        finding_id=f.finding_id,
                        criterion_id=str(filtered.get("criterion_id") or ""),
                        expires_on=exp,
                        milestone_label=str(filtered.get("milestone_label") or ""),
                        milestone_date=mdate,
                        hard=bool(filtered.get("hard", False)),
                    )
                )
    if screen_payload is None:
        return None
    return PrequalView(
        company_id=company_id,
        screen_result=str(screen_payload.get("screen_result") or "insufficient_evidence"),
        valid_until=_to_date(screen_payload.get("valid_until")),
        screen_finding_id=screen_fid,
        expiry_notices=tuple(notices),
    )


def extract_register_row(
    document_id: str,
    submittal_id: str,
    tables: Iterable[Any],
) -> RegisterRow | None:
    """Find a submittal register table row by submittal_id."""
    target = re.sub(r"[^a-z0-9]+", "", submittal_id.lower())
    for tbl in tables:
        header = [
            str(getattr(h, "text", h)).strip().lower() for h in (getattr(tbl, "header", None) or ())
        ]
        if not any("submittal" in h for h in header):
            continue
        rows = getattr(tbl, "rows", None) or ()
        sub_idx = next((i for i, h in enumerate(header) if "submittal" in h), None)
        rev_idx = next((i for i, h in enumerate(header) if "rev" in h), None)
        stat_idx = next((i for i, h in enumerate(header) if "stat" in h), None)
        sub_dt_idx = next((i for i, h in enumerate(header) if "submitted" in h), None)
        app_dt_idx = next((i for i, h in enumerate(header) if "approved" in h), None)
        po_dt_idx = next((i for i, h in enumerate(header) if "po" in h and "date" in h), None)
        if sub_idx is None:
            continue
        for row in rows:
            cells = [str(getattr(c, "text", c)).strip() for c in row]
            if sub_idx < len(cells) and re.sub(r"[^a-z0-9]+", "", cells[sub_idx].lower()) == target:
                return RegisterRow(
                    document_id=document_id,
                    submittal_id=cells[sub_idx],
                    revision=cells[rev_idx]
                    if rev_idx is not None and rev_idx < len(cells) and cells[rev_idx]
                    else None,
                    status=cells[stat_idx]
                    if stat_idx is not None and stat_idx < len(cells) and cells[stat_idx]
                    else None,
                    submitted_on=_to_date(cells[sub_dt_idx])
                    if sub_dt_idx is not None and sub_dt_idx < len(cells)
                    else None,
                    approved_on=_to_date(cells[app_dt_idx])
                    if app_dt_idx is not None and app_dt_idx < len(cells)
                    else None,
                    po_date=_to_date(cells[po_dt_idx])
                    if po_dt_idx is not None and po_dt_idx < len(cells)
                    else None,
                    evidence_ids=(),
                )
    return None
