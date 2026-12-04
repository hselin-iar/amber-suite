"""OpenItem builders per reason code (§P.6); flat answer schemas, deterministic ids."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from amber.core.contract.envelope import OpenItem
from amber.core.contract.ids import digest26
from amber.core.contract.registries import OpenItemReason

__all__ = ["ANSWER_DISPUTE", "ANSWER_EVIDENCE", "open_item"]

ReviewerReason = Literal[
    "REVIEW_CHALLENGE",
    "VALUE_CONFLICT",
    "CONDITION_MISMATCH",
    "EVIDENCE_INSUFFICIENT",
    "DOCUMENT_STALE",
]

ANSWER_DISPUTE: dict[str, Any] = {
    "type": "object",
    "properties": {
        "resolution": {
            "type": "string",
            "oneOf": [
                {"const": "first_holds", "title": "The first finding holds"},
                {"const": "second_holds", "title": "The second finding holds"},
                {"const": "both_hold", "title": "Both hold (different basis)"},
                {"const": "neither_holds", "title": "Neither holds"},
            ],
        },
        "note": {"type": "string", "maxLength": 500},
    },
    "required": ["resolution"],
}
ANSWER_EVIDENCE: dict[str, Any] = {
    "type": "object",
    "properties": {
        "outcome": {
            "type": "string",
            "oneOf": [
                {"const": "claim_holds", "title": "The claim holds against its evidence"},
                {"const": "claim_fails", "title": "The claim does not hold"},
                {"const": "rerun_producer", "title": "Re-run the producer"},
            ],
        },
        "note": {"type": "string", "maxLength": 500},
    },
    "required": ["outcome"],
}


def open_item(
    reason: ReviewerReason,
    *,
    key: str,
    needed: str,
    question: str,
    finding_ids: Sequence[str],
    blocking: bool,
    owner_role: str,
    answer_schema: dict[str, Any] | None = None,
) -> OpenItem:
    """`key` makes the id deterministic (OI-h(reason, key, findings))."""
    ids = sorted(set(finding_ids))
    return OpenItem(
        open_item_id="OI-" + digest26([reason, key, ids]),
        reason_code=OpenItemReason(reason),
        needed=needed,
        from_role="reviewer_challenger",
        question=question,
        answer_schema=answer_schema
        or (ANSWER_DISPUTE if reason == "VALUE_CONFLICT" else ANSWER_EVIDENCE),
        blocking=blocking,
        deadline=None,
        finding_ids=ids,
        owner_role=owner_role,
    )
