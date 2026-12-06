"""Pre-qualification outbound seam builders (DOC3-PQ §P.2.7, §P.14)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import get_args

from amber.core.contract import Finding, HandoffRequest, Region
from amber.core.contract.tasks.prequal import ScreenResult, VendorScreenSummaryPayload
from amber.core.contract.tasks.reviewer import ReviewCheckKind, ReviewFindingsTask
from amber.core.contract.tasks.vendor_discovery import (
    FindVendorsTask,
    Need,
    RegionSpec,
    TradeCode,
)
from amber.specialists.prequal.config import load_config
from amber.specialists.prequal.domain.size_band import SizeBandCfg, size_band_for
from amber.specialists.prequal.models import CriteriaSet

__all__ = ["build_discovery_followup", "build_review_handoff"]

_CONFIG_ROOT = Path(__file__).resolve().parents[4] / "config"
_DEFAULT_SIZE_BANDS = SizeBandCfg(Decimal("1000000"), Decimal("5000000"), Decimal("25000000"))
_DEFAULT_RADIUS_KM = Decimal("160")
_MAX_REVIEW_TARGETS = 40
_VALID_TRADE_CODES: frozenset[str] = frozenset(get_args(TradeCode))
_CSI_PRINTED = re.compile(r"^\d{2} \d{2} \d{2}$")
_CSI_SIX = re.compile(r"^\d{6}$")
_REVIEW_FINDING_TYPES = frozenset(
    {
        "possible_alteration",
        "coverage_term_issue",
        "registry_possible_match",
    }
)


def _is_review_target(finding: Finding) -> bool:
    if finding.freshness != "fresh" or not finding.evidence_ids:
        return False
    if finding.confidence.kind == "judgment" or finding.type in _REVIEW_FINDING_TYPES:
        return True
    rule_ids = finding.payload.get("rule_ids")
    return isinstance(rule_ids, list) and "PQ-5" in rule_ids


def build_review_handoff(
    findings: Sequence[Finding],
    *,
    max_targets: int = _MAX_REVIEW_TARGETS,
) -> tuple[HandoffRequest, ...]:
    """Build PQ-HO-1 `reviewer.review_findings` batches capped at `max_targets`."""
    if max_targets <= 0:
        raise ValueError("max_targets must be positive")
    targets = [f for f in findings if _is_review_target(f)]
    if not targets:
        return ()
    handoffs: list[HandoffRequest] = []
    for start in range(0, len(targets), max_targets):
        batch = targets[start : start + max_targets]
        target_ids = [f.finding_id for f in batch]
        needs_assumption = any(
            f.confidence.kind == "judgment" or f.type == "coverage_term_issue" for f in batch
        )
        check_kinds: list[ReviewCheckKind] = (
            ["assumption", "source_support"] if needs_assumption else ["source_support"]
        )
        task = ReviewFindingsTask(
            target_finding_ids=target_ids,
            check_kinds=check_kinds,
        )
        handoffs.append(
            HandoffRequest(
                target_specialist="reviewer_challenger",
                tool="reviewer.review_findings",
                task=task.model_dump(mode="json", exclude_none=True),
                mode="same_run",
                reason_code="REVIEW_REQUESTED",
                finding_ids=target_ids,
            )
        )
    return tuple(handoffs)


def _printed_csi(raw: str) -> str | None:
    head = raw.split(".", 1)[0].strip()
    if _CSI_PRINTED.fullmatch(head):
        return head
    if _CSI_SIX.fullmatch(head):
        return f"{head[:2]} {head[2:4]} {head[4:6]}"
    return None


def _pick_trade_code(
    explicit: TradeCode | None,
    criteria: CriteriaSet,
) -> TradeCode | None:
    if explicit is not None:
        return explicit
    for candidate in criteria.trade_scope.trade_codes:
        norm = candidate.strip().upper()
        if norm in _VALID_TRADE_CODES:
            return norm  # type: ignore[return-value]
    return None


def _size_bands_for(criteria: CriteriaSet, override: SizeBandCfg | None) -> SizeBandCfg:
    if override is not None:
        return override
    try:
        cfg = load_config(_CONFIG_ROOT, criteria.policy_profile_id)
    except FileNotFoundError:
        return _DEFAULT_SIZE_BANDS
    rp = cfg.rule_pack
    try:
        return SizeBandCfg(
            Decimal(str(rp["size_band.first"].value)),
            Decimal(str(rp["size_band.second"].value)),
            Decimal(str(rp["size_band.third"].value)),
        )
    except (KeyError, ValueError, TypeError):
        return _DEFAULT_SIZE_BANDS


def _scope_summary(criteria: CriteriaSet) -> str:
    parts: list[str] = []
    if criteria.trade_scope.trade_codes:
        parts.append("trades " + ", ".join(criteria.trade_scope.trade_codes[:3]))
    if criteria.trade_scope.csi_sections:
        parts.append("CSI " + ", ".join(criteria.trade_scope.csi_sections[:3]))
    if criteria.work_states:
        parts.append("states " + ", ".join(criteria.work_states[:4]))
    summary = "Pre-qualification candidate search"
    if parts:
        summary += ": " + "; ".join(parts)
    return summary[:300]


def build_discovery_followup(
    outcomes: Sequence[VendorScreenSummaryPayload],
    criteria: CriteriaSet,
    *,
    anchor: Region,
    candidate_floor: int = 1,
    target_count: int | None = None,
    trade_code: TradeCode | None = None,
    size_bands: SizeBandCfg | None = None,
    summary_finding_ids: Sequence[str] = (),
) -> HandoffRequest | None:
    """Build PQ-HO-2 follow-up `FindVendorsTask` if usable count < floor."""
    usable = sum(
        1
        for item in outcomes
        if item.screen_result in {ScreenResult.criteria_met, ScreenResult.flagged}
    )
    if usable >= candidate_floor:
        return None
    count = target_count if target_count is not None else min(candidate_floor - usable, 10)
    if count <= 0:
        return None

    picked_trade = _pick_trade_code(trade_code, criteria)
    spec_section = next(
        (
            formatted
            for raw in criteria.trade_scope.csi_sections
            if (formatted := _printed_csi(raw)) is not None
        ),
        None,
    )
    if picked_trade is None and spec_section is None:
        picked_trade = "GENERAL_BUILDING"

    bands = _size_bands_for(criteria, size_bands)
    band = size_band_for(criteria.package_value_usd, bands)
    need = Need(
        kind="TRADE",
        trade_code=picked_trade,
        spec_section=spec_section,
        size_band=band,
        scope_summary=_scope_summary(criteria),
    )
    task = FindVendorsTask(
        need=need,
        region=RegionSpec(anchor=anchor, radius_km=_DEFAULT_RADIUS_KM),
        roles=["SUBCONTRACTOR", "INSTALLER"],
        target_count=min(count, 25),
        exclude_company_ids=[item.company_id for item in outcomes],
    )
    return HandoffRequest(
        target_specialist="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        task=task.model_dump(mode="json", exclude_none=True, exclude={"context"}),
        mode="follow_up",
        reason_code="PQ-HO-2",
        finding_ids=list(summary_finding_ids),
    )
