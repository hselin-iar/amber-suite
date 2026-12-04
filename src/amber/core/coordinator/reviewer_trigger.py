"""Reviewer triggers, coordinator side (DOC3-reviewer_challenger §P.3.6; A10 row 12).

The reviewer is a leaf (`LEAF_SPECIALISTS` in `handoffs.py`): it never asks for work. The
coordinator decides what it reviews and owns every write a review causes:

- `evaluate_triggers` picks targets from the package's findings by plan size (TR-1..TR-5);
- `sample_spot_checks` adds the seeded TR-8 sample of verified-band findings (RC-8);
- `complete_review_task` fills the coordinator-owned task fields and splits the call by producer
  model and by 40 targets;
- `apply_review_effects` writes `Finding.dispute_state` (RC-21) and `ReviewLink.state`, pauses
  items (RC-5), strikes uncited equivalence words (RC-4) and stops at round 2 (RC-6);
- `readiness_cap` is RC-15: a read-time cap (an open review link makes the target band `Check`
  and not ready); nothing is written on the target.

Pure functions except the effect writers (`apply_review_effects`, `clear_by_rerun`,
`resolve_by_human`), which write only through `ReviewEffectsStore`. TR-6 arrives as a sender's
handoff (routed by `handoffs.route`); `round_for` reads the target's earlier links (RC-6).
"""

from __future__ import annotations

import hashlib
import math
import random
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Protocol, cast

from amber.core.contract.base import TaskSize
from amber.core.contract.envelope import Envelope
from amber.core.contract.finding import Finding
from amber.core.specialist import ProfileView

__all__ = [
    "MAX_TARGETS",
    "REVIEWER",
    "RULE_TRIGGER_ORDER",
    "LinkRow",
    "ProducedFinding",
    "ProducerModel",
    "ReviewEffects",
    "ReviewEffectsStore",
    "RoundInfo",
    "TriggerHit",
    "apply_review_effects",
    "clear_by_rerun",
    "complete_review_task",
    "consistency_task",
    "evaluate_triggers",
    "pairwise_tasks",
    "planned_effects",
    "readiness_cap",
    "readiness_caps",
    "resolve_by_human",
    "reviewer_enabled",
    "round_for",
    "sample_spot_checks",
]

REVIEWER = "reviewer_challenger"
REVIEW_FINDINGS = "reviewer.review_findings"
CHECK_CONSISTENCY = "reviewer.check_consistency"
CHALLENGE_PAIRWISE = "reviewer.challenge_pairwise"
MAX_TARGETS = 40
"""`ReviewFindingsTask.target_finding_ids` max_length (§P.2.2)."""
RULE_TRIGGER_ORDER = ("TR-1", "TR-2", "TR-3", "TR-4", "TR-5", "TR-6", "TR-7", "TR-8")

ToolName = Literal[
    "reviewer.review_findings", "reviewer.check_consistency", "reviewer.challenge_pairwise"
]

# RC-21: reviewer finding types that dispute their targets (coordinator writes dispute_state)
DISPUTING = frozenset(
    {"cross_specialist_inconsistency", "memo_status_mismatch", "reviewer_disagreement"}
)
# Reviewer outcome types that are flags (an open ReviewLink); the rest are not
NOT_FLAGS = frozenset(
    {"no_challenge_raised", "review_inconclusive", "spot_check_selected", "instruction_text_quoted"}
)
# TR-5: lead_time types schedule_risk consumes that need a cross-specialist check
TR5_LEAD_TIME_TYPES = frozenset({"quote_optimistic", "quote_conflict", "evidence_conflict"})
_AGREEMENT = re.compile(r"agreement\s*[=:]\s*([0-9]*\.?[0-9]+)")


@dataclass(frozen=True)
class ProducedFinding:
    """A finding with the specialist and result that produced it (the coordinator's view)."""

    specialist: str
    finding: Finding
    result_id: str = ""


@dataclass(frozen=True)
class TriggerHit:
    code: str
    finding_id: str
    tool: ToolName = REVIEW_FINDINGS
    check_kinds: tuple[str, ...] | None = None


@dataclass(frozen=True)
class ProducerModel:
    """The model behind a target finding (`ResolvedModel` family and id); unknown -> None."""

    family: str | None
    model_id: str | None


@dataclass(frozen=True)
class RoundInfo:
    round_no: int = 1
    parent_correlation_id: str | None = None


# --- triggers -------------------------------------------------------------------------------------


def reviewer_enabled(profile: ProfileView) -> bool:
    """Profile flag `reviewer.enabled` (A2 ablation); on unless the profile turns it off."""
    return profile.flags.get("reviewer.enabled", True) is not False


def _agreement_below_one(method: str) -> bool:
    m = _AGREEMENT.search(method)
    if m is None:
        return False
    try:
        return Decimal(m.group(1)) < 1
    except InvalidOperation:
        return False


def _tr4(p: ProducedFinding) -> bool:
    f = p.finding
    if p.specialist != "bid_leveling" or f.type != "ordering_statement":
        return False
    return (
        f.payload.get("too_close_to_call") is True
        or f.payload.get("rank_robust_to_commercial") is False
    )


def _tr5(p: ProducedFinding, consumed_by_schedule: frozenset[str]) -> bool:
    f = p.finding
    return (
        p.specialist == "lead_time_prediction"
        and f.type in TR5_LEAD_TIME_TYPES
        and f.finding_id in consumed_by_schedule
    )


def evaluate_triggers(
    findings: Sequence[ProducedFinding], plan_size: TaskSize, profile: ProfileView
) -> list[TriggerHit]:
    """Small plans: none. Medium: TR-5 only (cross-specialist, RC-13). Large: TR-1..TR-5.
    Reviewer findings are never targets (E2). Sorted by (finding id, trigger order)."""
    if plan_size == "small" or not findings:
        return []
    consumed = frozenset(
        ref
        for p in findings
        if p.specialist == "schedule_delivery_risk"
        for ref in _upstream_refs(p.finding)
    )
    hits: list[TriggerHit] = []
    for p in findings:
        f = p.finding
        if p.specialist == REVIEWER:
            continue
        if _tr5(p, consumed):
            hits.append(TriggerHit("TR-5", f.finding_id, CHECK_CONSISTENCY, ("consistency",)))
        if plan_size != "large":
            continue
        if f.confidence.kind == "judgment":
            hits.append(TriggerHit("TR-1", f.finding_id))
        if _agreement_below_one(f.confidence.method):
            hits.append(TriggerHit("TR-2", f.finding_id))
        if f.severity == "blocking":
            hits.append(TriggerHit("TR-3", f.finding_id))
        if _tr4(p):
            hits.append(TriggerHit("TR-4", f.finding_id, CHALLENGE_PAIRWISE, ("pairwise",)))
    return sorted(hits, key=lambda h: (h.finding_id, RULE_TRIGGER_ORDER.index(h.code)))


def _upstream_refs(f: Finding) -> list[str]:
    """Finding ids a schedule_risk finding consumed (`payload.stages[*].source_ref`)."""
    stages: Any = f.payload.get("stages")
    if not isinstance(stages, list):
        return []
    out: list[str] = []
    for stage in cast(list[Any], stages):
        if isinstance(stage, Mapping):
            ref: Any = cast(Mapping[str, Any], stage).get("source_ref")
            if isinstance(ref, str):
                out.append(ref)
    return out


def sample_spot_checks(
    findings: Sequence[ProducedFinding],
    rate: Decimal,
    seed: str,
    *,
    large: bool,
    min_one: bool = True,
    already_reviewed: Iterable[str] = (),
) -> list[str]:
    """RC-8 (TR-8): `ceil(rate x n)` of the verified-band (`high`) findings and earlier
    `no_challenge_raised` targets (`already_reviewed`), at least one on a Large package when
    `min_one` (`spot_check.min_one_large`); the same seed gives the same sample (the reviewer's
    `domain.sampling.spot_check_pick` algorithm)."""
    if not large:
        return []
    pool = sorted(
        {
            p.finding.finding_id
            for p in findings
            if p.specialist != REVIEWER and p.finding.confidence.band == "high"
        }
        | set(already_reviewed)
    )
    if not pool:
        return []
    n = math.ceil(rate * len(pool))
    if min_one:
        n = max(n, 1)
    if n == 0:
        return []
    rng = random.Random(int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16))
    return sorted(rng.sample(pool, min(n, len(pool))))


# --- TR-4 / TR-5 tasks (built from the producers' payloads; §P.14 seam registry) ---------------


def pairwise_tasks(p: ProducedFinding) -> list[dict[str, Any]]:
    """TR-4: `challenge_pairwise` tasks for a bid_leveling `ordering_statement`, one per
    driving line (§P.2.6): its `driving_finding_ids` read as consecutive (left, right)
    line_mapping pairs, question `same_scope`. An unpaired trailing id is not asked."""
    driving: Any = p.finding.payload.get("driving_finding_ids")
    ids = [str(d) for d in cast(list[Any], driving)] if isinstance(driving, list) else []
    ids = list(dict.fromkeys(ids))
    return [
        {
            "comparison_finding_id": p.finding.finding_id,
            "left_ref": {"finding_id": ids[i]},
            "right_ref": {"finding_id": ids[i + 1]},
            "question": "same_scope",
            "trigger_codes": ["TR-4"],
        }
        for i in range(0, len(ids) - 1, 2)
    ]


def consistency_task(
    lead_time: ProducedFinding, findings: Sequence[ProducedFinding]
) -> dict[str, Any] | None:
    """TR-5: a `check_consistency` task over a lead_time finding and the schedule_risk findings
    that consumed it (subject: the lead_time item, else its subject key). None when no consumer
    is found (the task needs two specialists)."""
    fid = lead_time.finding.finding_id
    consumers = [
        p.finding.finding_id
        for p in findings
        if p.specialist == "schedule_delivery_risk" and fid in _upstream_refs(p.finding)
    ]
    if not consumers:
        return None
    item: Any = lead_time.finding.payload.get("item_id")
    ref = str(item) if isinstance(item, str) and item else lead_time.finding.subject_key
    return {
        "subject": {"kind": "item", "ref_id": ref[:128]},
        "finding_ids": [fid, *consumers][:20],
        "trigger_codes": ["TR-5"],
    }


# --- task completion ----------------------------------------------------------------------------


def _codes(partial: Mapping[str, Any], hits: Iterable[TriggerHit]) -> list[str]:
    sent: Any = partial.get("trigger_codes") or []
    codes = {str(c) for c in sent} | {h.code for h in hits}
    return sorted(codes, key=RULE_TRIGGER_ORDER.index)


def complete_review_task(
    partial: Mapping[str, Any],
    hits: Sequence[TriggerHit],
    *,
    producers: Mapping[str, ProducerModel | None],
    current_rubric: str,
    round_info: RoundInfo = RoundInfo(),
) -> list[dict[str, Any]]:
    """Fill the coordinator-owned `review_findings` fields (§P.2.6) and split the call by
    distinct (producer family, producer model id) and by 40 targets. Trigger codes are the union
    of the sender's and the coordinator's, in trigger order. A sender's explicit values win."""
    sent = cast(list[str], partial.get("target_finding_ids") or [])
    targets: list[str] = list(dict.fromkeys(sent))
    for h in hits:
        if h.tool == REVIEW_FINDINGS and h.finding_id not in targets:
            targets.append(h.finding_id)
    groups: dict[tuple[str | None, str | None], list[str]] = {}
    for t in targets:
        p = producers.get(t)
        key = (None, None) if p is None else (p.family, p.model_id)
        groups.setdefault(key, []).append(t)
    codes = _codes(partial, [h for h in hits if h.finding_id in targets])
    out: list[dict[str, Any]] = []
    for (family, model_id), ids in sorted(groups.items(), key=lambda kv: (str(kv[0]), kv[1])):
        for start in range(0, len(ids), MAX_TARGETS):
            chunk = ids[start : start + MAX_TARGETS]
            memo_lines = cast(list[Mapping[str, Any]], partial.get("memo_lines") or [])
            memo = [m for m in memo_lines if set(m.get("cited_finding_ids") or []) <= set(chunk)]
            task = {
                **dict(partial),
                "target_finding_ids": chunk,
                "trigger_codes": codes,
                "rubric_version": partial.get("rubric_version") or current_rubric,
                "round_no": round_info.round_no,
                "parent_correlation_id": round_info.parent_correlation_id,
                "producer_model_family": partial.get("producer_model_family") or family,
                "producer_model_id": partial.get("producer_model_id") or model_id,
            }
            if "memo_lines" in partial:
                task["memo_lines"] = memo
            out.append(task)
    return out


# --- effects ------------------------------------------------------------------------------------


LinkState = Literal["open", "resolved_by_human", "cleared_by_rerun", "superseded"]


@dataclass(frozen=True)
class LinkRow:
    """One stored review link of a target (any state)."""

    review_finding_id: str
    round_no: int
    state: LinkState
    correlation_id: str
    target_output_hash: str
    check_kind: str = ""
    target_subject_key: str = ""


class ReviewEffectsStore(Protocol):
    """The coordinator's writes after a review. `dispute_state` and `ReviewLink.state` have
    exactly one writer (this port); `ReviewerRepo` only creates links as `open`."""

    async def set_dispute_state(
        self, finding_id: str, state: Literal["none", "disputed", "resolved"]
    ) -> None: ...

    def open_links(self, target_finding_id: str) -> list[tuple[str, int]]:
        """(review_finding_id, round_no) of the target's open review links."""
        ...

    def link_state(self, review_finding_id: str, target_finding_id: str) -> LinkState | None:
        """The link's state, or None when the reviewer stored no such link."""
        ...

    async def set_link_state(
        self, review_finding_id: str, target_finding_id: str, state: LinkState
    ) -> bool:
        """Move an open link out of `open`; False (nothing written) if it already left it."""
        ...

    async def dispute_if_open(self, review_finding_id: str, target_finding_id: str) -> bool:
        """In one transaction: write `dispute_state='disputed'` on the target unless this
        review finding's link has left `open` (a settled challenge never reopens). True when
        written."""
        ...

    def links(self, target_finding_id: str) -> list[LinkRow]:
        """Every stored link of the target, any state, oldest round first."""
        ...

    async def settle_link(
        self, review_finding_id: str, target_finding_id: str, state: LinkState
    ) -> bool:
        """In one transaction: move an open link to `state` and, when no link of the target
        stays open, write `dispute_state='resolved'`. False (nothing written) when the link
        already left `open`."""
        ...


@dataclass
class ReviewEffects:
    disputed: list[str] = field(default_factory=lambda: list[str]())
    paused_items: list[str] = field(default_factory=lambda: list[str]())
    """Target finding ids whose item is paused (RC-5: a blocking reviewer flag)."""
    struck_equivalence: list[str] = field(default_factory=lambda: list[str]())
    """Targets whose "equivalent" wording is struck from the package summary (RC-4)."""
    superseded_links: list[tuple[str, str]] = field(default_factory=lambda: list[tuple[str, str]]())
    escalated: list[str] = field(default_factory=lambda: list[str]())
    """Targets flagged again in round 2: escalated to procurement_manager, no third round (RC-6)."""
    follow_up_allowed: bool = True


def planned_effects(env: Envelope, *, round_info: RoundInfo = RoundInfo()) -> ReviewEffects:
    """The effects one reviewer envelope implies, with no store access: RC-5 paused items, RC-4
    struck equivalence wording and RC-6 escalation. The same envelope always gives the same
    effects, so a replayed node rebuilds its package notes without writing again."""
    fx = ReviewEffects()
    flagged: set[str] = set()
    for f in env.findings:
        if f.type in NOT_FLAGS:
            continue
        targets = list(f.target_finding_ids)
        flagged.update(targets)
        if f.severity == "blocking":
            fx.paused_items.extend(t for t in targets if t not in fx.paused_items)
        if f.type == "equivalence_unsupported" and f.payload.get("cause") == "one_side_uncited":
            fx.struck_equivalence.extend(t for t in targets if t not in fx.struck_equivalence)
    if round_info.round_no >= 2:
        fx.escalated = sorted(flagged)
        fx.follow_up_allowed = False
    return fx


async def apply_review_effects(
    env: Envelope, store: ReviewEffectsStore, *, round_info: RoundInfo = RoundInfo()
) -> ReviewEffects:
    """The coordinator-owned effects of one reviewer envelope (§P.3.6): `planned_effects` plus
    the store writes (RC-21 disputes, superseded links). RC-15 is not written: readiness reads
    the open links (`readiness_cap`)."""
    fx = planned_effects(env, round_info=round_info)
    for f in env.findings:
        if f.type not in DISPUTING:
            continue
        for t in f.target_finding_ids:
            if t in fx.disputed:
                continue
            # a challenge already settled (resolved, cleared or superseded) never reopens
            # the target's dispute; the check and the write are one transaction
            if await store.dispute_if_open(f.finding_id, t):
                fx.disputed.append(t)
    flagged = {t for f in env.findings if f.type not in NOT_FLAGS for t in f.target_finding_ids}
    current = {f.finding_id for f in env.findings}
    for t in sorted(flagged):
        rows = store.links(t)
        kinds = {r.check_kind for r in rows if r.review_finding_id in current}
        for r in rows:
            # only an earlier round's open link of the same check kind is superseded (rounds
            # are keyed by target and check kind, DOC3 §P.5); a TR-1 and a TR-5 review of the
            # same target in one round leave each other's links alone
            if (
                r.state != "open"
                or r.review_finding_id in current
                or r.round_no >= round_info.round_no
                or (kinds and r.check_kind not in kinds)
            ):
                continue
            if await store.set_link_state(r.review_finding_id, t, "superseded"):
                fx.superseded_links.append((r.review_finding_id, t))
    return fx


async def clear_by_rerun(store: ReviewEffectsStore, target_finding_id: str) -> list[str]:
    """A re-run of the producer that clears the challenge: its open links become
    `cleared_by_rerun` and `dispute_state` becomes `resolved` (each link and the dispute in
    one transaction, so a failure leaves the link open to settle again)."""
    return [
        rid
        for rid, _ in store.open_links(target_finding_id)
        if await store.settle_link(rid, target_finding_id, "cleared_by_rerun")
    ]


async def resolve_by_human(
    store: ReviewEffectsStore, target_finding_id: str, *, review_finding_id: str
) -> bool:
    """A `HumanDecision` of kind dispute_resolution on the link. Returns False, writing
    nothing, when the link is no longer open (superseded or cleared meanwhile)."""
    return await store.settle_link(review_finding_id, target_finding_id, "resolved_by_human")


def round_for(
    store: ReviewEffectsStore,
    target_finding_id: str,
    *,
    correlation_id: str,
    rounds_max: int,
    output_hash: str | None,
    check_kind: str | None = None,
) -> RoundInfo | None:
    """RC-6: the round this request's review of the target is, keyed by target and check kind.
    Links of this correlation id (a re-call of the same request) do not count. The next round
    starts only after a producer re-run that changed the target (`output_hash` differs from
    the last round's); an unchanged re-run is the same round. None: no further review (round
    `rounds_max` already reached, or the target is unchanged since a round past 1)."""
    earlier = [
        r
        for r in store.links(target_finding_id)
        if r.correlation_id != correlation_id and (check_kind is None or r.check_kind == check_kind)
    ]
    if not earlier:
        return RoundInfo()
    last = max(earlier, key=lambda r: (r.round_no, r.review_finding_id))
    if output_hash is not None and output_hash == last.target_output_hash:
        return RoundInfo() if last.round_no == 1 else None
    if last.round_no >= rounds_max:
        return None
    return RoundInfo(last.round_no + 1, last.correlation_id)


def readiness_caps(
    findings: Sequence[Finding], store: ReviewEffectsStore
) -> dict[str, Literal["Check"]]:
    """RC-15 over the store's open links (read time, nothing written)."""
    return readiness_cap(
        findings, (f.finding_id for f in findings if store.open_links(f.finding_id))
    )


def readiness_cap(
    findings: Sequence[Finding], open_link_targets: Iterable[str]
) -> dict[str, Literal["Check"]]:
    """RC-15 (read time): a finding with an open review link shows band `Check` and does not
    count towards "ready". Returns the capped finding ids; the findings are not changed."""
    open_ids = set(open_link_targets)
    return {f.finding_id: "Check" for f in findings if f.finding_id in open_ids}
