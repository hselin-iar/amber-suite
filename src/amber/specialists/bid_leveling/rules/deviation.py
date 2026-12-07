"""Deviation, compliance, and taxonomy classification rules BL-4, BL-12, BL-14, BL-20."""

from __future__ import annotations

from amber.core.contract.tasks.bid_leveling import ProcurementMode
from amber.specialists.bid_leveling.config import BlConfig
from amber.specialists.bid_leveling.domain.severity import severity_for
from amber.specialists.bid_leveling.ids import BL_4, BL_12, BL_14, BL_20
from amber.specialists.bid_leveling.models import BidderBundle, RuleCheck, RuleEffect
from amber.specialists.bid_leveling.open_items import make_open_item
from amber.specialists.bid_leveling.statements import topic

__all__ = ["check_bl4", "check_bl12", "check_bl14", "check_bl20"]


def check_bl4(bundle: BidderBundle, mode: ProcurementMode, cfg: BlConfig) -> RuleEffect:
    """BL-4: exclusion or condition in a configured safety/code/warranty category."""
    hit_terms = [
        t
        for t in bundle.terms
        if (t.category_tag and t.category_tag in cfg.bl4_categories)
        or (t.taxonomy_code and t.taxonomy_code in cfg.bl4_categories)
    ]
    if not hit_terms:
        return RuleEffect(
            rule_id=BL_4,
            checks=(RuleCheck(BL_4, "pass", bundle.bidder_id, "BL-4 no material category hit"),),
        )
    cat = hit_terms[0].category_tag or str(hit_terms[0].taxonomy_code)
    return RuleEffect(
        rule_id=BL_4,
        checks=(RuleCheck(BL_4, "fail", bundle.bidder_id, f"BL-4 material category {cat}"),),
        findings=(
            (
                "possible_material_deviation",
                {
                    "bidder_id": bundle.bidder_id,
                    "source_rule": "BL-4",
                    "category": cat,
                    "term_ids": [t.term_id for t in hit_terms],
                    "procurement_mode": mode,
                },
            ),
        ),
        open_items=(
            make_open_item(
                reason_code="MATERIAL_DEVIATION_RULING",
                blocking=True,
                owner_role="contracting_officer" if mode != "private" else "design_reviewer",
                bidder_id=bundle.bidder_id,
                question=(
                    f"Rule on material deviation category {cat} for bidder {bundle.bidder_id}."
                ),
            ),
        ),
        status_floor="needs_human",
        hold_reason="BL-4",
    )


def check_bl12(bundle: BidderBundle) -> RuleEffect:
    """BL-12: Q-SUB / Q-DEV / alternate line mapping -> held_compliance + COMPLIANCE_PENDING."""
    comp_terms = [t for t in bundle.terms if t.taxonomy_code in ("Q-SUB", "Q-DEV")]
    alt_maps = [m for m in bundle.mappings if m.status == "alternate"]
    if not comp_terms and not alt_maps:
        return RuleEffect(
            rule_id=BL_12,
            checks=(RuleCheck(BL_12, "pass", bundle.bidder_id, "BL-12 no Q-SUB/Q-DEV/alternate"),),
        )
    return RuleEffect(
        rule_id=BL_12,
        checks=(
            RuleCheck(BL_12, "fail", bundle.bidder_id, "BL-12 compliance verification required"),
        ),
        open_items=(
            make_open_item(
                reason_code="COMPLIANCE_PENDING",
                blocking=True,
                owner_role="design_reviewer",
                bidder_id=bundle.bidder_id,
                question=f"Complete submittal compliance check (BL-HO-1) for {bundle.bidder_id}.",
            ),
        ),
        status_floor="partial",
        hold_reason="BL-12",
    )


def check_bl14(bundle: BidderBundle, mode: ProcurementMode) -> RuleEffect:
    """BL-14: C-ESC under federal_sealed, C-TERMS anywhere, or referenced T&Cs absent."""
    tcs_missing = "tcs_referenced_not_supplied" in bundle.intake_problems
    bad_terms = [
        t
        for t in bundle.terms
        if t.taxonomy_code is not None and severity_for(t.taxonomy_code, mode, {})[1]
    ]
    if not bad_terms and not tcs_missing:
        return RuleEffect(
            rule_id=BL_14,
            checks=(RuleCheck(BL_14, "pass", bundle.bidder_id, "BL-14 no jurisdiction deviation"),),
        )
    cat = "C-TERMS:missing_tcs" if tcs_missing else f"{bad_terms[0].taxonomy_code}:{mode}"
    oi_reason = "TCS_NOT_SUPPLIED" if tcs_missing else "MATERIAL_DEVIATION_RULING"
    return RuleEffect(
        rule_id=BL_14,
        checks=(RuleCheck(BL_14, "fail", bundle.bidder_id, f"BL-14 {cat}"),),
        findings=(
            (
                "possible_material_deviation",
                {
                    "bidder_id": bundle.bidder_id,
                    "source_rule": "BL-14",
                    "category": cat,
                    "term_ids": [t.term_id for t in bad_terms],
                    "procurement_mode": mode,
                },
            ),
        ),
        open_items=(
            make_open_item(
                reason_code=oi_reason,
                blocking=True,
                owner_role="procurement_manager" if tcs_missing else "contracting_officer",
                bidder_id=bundle.bidder_id,
                question=(
                    f"A term in {bundle.bidder_id} departs from your terms: "
                    f"{topic(cat.split(':')[0])}. Should the bidder be asked to drop it?"
                ),
            ),
        ),
        status_floor="needs_human",
        hold_reason="BL-14",
    )


def check_bl20(bundle: BidderBundle, cfg: BlConfig) -> RuleEffect:
    """BL-20: unclassified term or low taxonomy agreement < bl20_agreement (no 27th code)."""
    unclassified = [
        t
        for t in bundle.terms
        if t.taxonomy_status == "unclassified"
        or t.taxonomy_code is None
        or t.agreement < cfg.bl20_agreement
    ]
    if not unclassified:
        return RuleEffect(
            rule_id=BL_20,
            checks=(
                RuleCheck(BL_20, "pass", bundle.bidder_id, "BL-20 all terms classified cleanly"),
            ),
        )
    return RuleEffect(
        rule_id=BL_20,
        checks=(
            RuleCheck(
                BL_20, "fail", bundle.bidder_id, f"BL-20 {len(unclassified)} unclassified terms"
            ),
        ),
        open_items=(
            make_open_item(
                reason_code="EVIDENCE_INSUFFICIENT",
                blocking=False,
                owner_role="estimator",
                bidder_id=bundle.bidder_id,
                question=(
                    f"Classify {len(unclassified)} unclassified clause(s) for {bundle.bidder_id}."
                ),
            ),
        ),
    )
