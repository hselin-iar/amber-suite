"""Deterministic candidate activity ranking for item linking (DOC3 §P.3.2)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal

from rapidfuzz import fuzz

from amber.core.contract.tasks.schedule_risk import DeliveryItem, LinkBasis
from amber.specialists.schedule_risk.models import (
    Activity,
    LinkCandidateRecord,
    RegisterRow,
    ScheduleModel,
)

__all__ = ["candidate_activities"]


def _norm_spec(spec: str | None) -> str:
    if not spec:
        return ""
    return re.sub(r"\D+", "", spec)


def _match_basis_and_score(
    act: Activity,
    item: DeliveryItem,
    caller_refs: set[str],
    spec_digits: str,
    register_submittal_match: bool,
) -> tuple[Decimal, LinkBasis] | None:
    if act.activity_ref in caller_refs or act.code in caller_refs:
        return Decimal("1.00"), LinkBasis.caller_supplied

    haystack = " ".join((act.code, act.name, act.wbs_path, act.notes_text))
    haystack_digits = re.sub(r"\D+", "", haystack)

    if register_submittal_match and item.submittal_id:
        sub_norm = re.sub(r"[^a-z0-9]+", "", item.submittal_id.lower())
        act_norm = re.sub(r"[^a-z0-9]+", "", haystack.lower())
        if sub_norm and sub_norm in act_norm:
            return Decimal("0.95"), LinkBasis.submittal_register_ref

    if spec_digits and spec_digits in haystack_digits:
        return Decimal("0.90"), LinkBasis.spec_section_match

    sim = Decimal(str(round(fuzz.token_set_ratio(item.description or "", act.name) / 100.0, 4)))
    if sim > Decimal("0.20"):
        return sim, LinkBasis.name_similarity_only
    return None


def candidate_activities(
    model: ScheduleModel,
    item: DeliveryItem,
    k: int = 5,
    *,
    register_rows: Sequence[RegisterRow] = (),
) -> list[LinkCandidateRecord]:
    """Return top-k deterministic candidate activities, excluding LOE and WBS summary rows."""
    caller_refs = set(item.activity_refs)
    spec_digits = _norm_spec(item.spec_section)
    reg_matches_item = any(
        item.submittal_id is not None and r.submittal_id == item.submittal_id for r in register_rows
    )

    scored: list[LinkCandidateRecord] = []
    for act in model.activities.values():
        if act.activity_type in ("loe", "wbs_summary"):
            continue
        matched = _match_basis_and_score(act, item, caller_refs, spec_digits, reg_matches_item)
        if matched is not None:
            score, basis = matched
            scored.append(
                LinkCandidateRecord(activity_ref=act.activity_ref, score=score, basis=basis)
            )

    scored.sort(key=lambda c: (-c.score, c.activity_ref))
    return scored[:k]
