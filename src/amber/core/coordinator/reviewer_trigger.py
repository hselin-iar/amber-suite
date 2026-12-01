"""Reviewer triggers, coordinator side (DOC3-reviewer_challenger §P.3.6) — A8 skeleton.

A8 ships the four entry points with no trigger firing and nothing calls them yet; A10 row 12
wires them into the scheduler (before the package returns) and fills TR-1..TR-8, task
completion (split by producer family and 40 targets), the seeded spot-check sample and the
review effects (RC-4/5/6/21, ReviewLink).
`LEAF_SPECIALISTS` lives in `handoffs.py`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from amber.core.contract.base import TaskSize
from amber.core.contract.envelope import Envelope
from amber.core.contract.finding import Finding
from amber.core.specialist import ProfileView

__all__ = [
    "ReviewEffects",
    "TriggerHit",
    "apply_review_effects",
    "complete_review_task",
    "evaluate_triggers",
    "sample_spot_checks",
]


@dataclass(frozen=True)
class TriggerHit:
    code: str
    finding_id: str
    check_kinds: tuple[str, ...] | None = None


@dataclass
class ReviewEffects:
    disputed: list[str] = field(default_factory=lambda: [])
    paused_items: list[str] = field(default_factory=lambda: [])
    escalated: bool = False


def evaluate_triggers(
    findings: Sequence[Finding], plan_size: TaskSize, profile: ProfileView
) -> list[TriggerHit]:
    """Small plans: none. Medium: RC-13 only. Large: TR-1..TR-8 (A10). A8: none fire."""
    return []


def complete_review_task(
    partial: dict[str, Any], hits: Sequence[TriggerHit], **_: Any
) -> list[dict[str, Any]]:
    """A10 splits by producer and 40 targets and fills producer/rubric/round fields."""
    return [dict(partial)]


def sample_spot_checks(
    findings: Sequence[Finding], rate: Decimal, seed: str, *, large: bool
) -> list[str]:
    """A10: seeded TR-8 sample of verified-band findings. A8: none."""
    return []


def apply_review_effects(env: Envelope) -> ReviewEffects:
    """A10: coordinator-owned writes after a review (dispute_state, ReviewLink). A8: none."""
    return ReviewEffects()
