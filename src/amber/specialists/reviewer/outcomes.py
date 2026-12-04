"""Model-lane outcomes (DOC3-RC §P.3.5 `post_core` step 5): one finding per (target, check kind),
memo line or pairwise comparison, from the submitted statement answers.

Types come from `rules.support.finding_type_for`, severity from the rule pack's `severity.map`,
confidence from `confidence_for` (never model text). An item that released no verdict (no
submission, a format failure, no own quote that passed V1-V2, or `cannot_assess`) gives
`review_inconclusive` citing the reviewer's own quotes, or computed RC-17 evidence when there are
none. Consistency and memo items that release no verdict keep the 10a fallback: a blocking
REVIEW_CHALLENGE open item and no finding (their inconclusive payload has no field key or memo
id to keep the subject unique).

RC-18: an item whose model was unavailable (its unit, or its second trial) gives
`review_inconclusive(model_unavailable)` with a REVIEW_CHALLENGE ("not reviewed by the model"),
blocking when the finding is (a blocking target), instead of the RC-17 EVIDENCE_INSUFFICIENT.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from amber.core.contract.base import Severity
from amber.core.contract.envelope import CheckRun
from amber.core.contract.finding import Finding
from amber.core.contract.tasks.reviewer import EquivalenceCause, ReviewFindingType, Verdict
from amber.specialists.reviewer import ids
from amber.specialists.reviewer.confidence import confidence_for
from amber.specialists.reviewer.config import ReviewerConfig
from amber.specialists.reviewer.domain.severity import max_severity, severity_for
from amber.specialists.reviewer.findings import GATE_CALC, FindingFactory, code_evidence
from amber.specialists.reviewer.models import ItemSession, ReviewItem, RunState, Submitted
from amber.specialists.reviewer.open_items import open_item
from amber.specialists.reviewer.rules import abstain, gates, second_signal
from amber.specialists.reviewer.rules.pairwise import apply_orders
from amber.specialists.reviewer.rules.support import finding_type_for

__all__ = ["ModelOutcomes", "build_model_outcomes", "owner_role", "record_outcome"]

_CAUSE: dict[str, EquivalenceCause] = {
    "R-EQ-1": "one_side_uncited",
    "R-EQ-2": "category_mismatch",
    "R-EQ-3": "quantity_type_mismatch",
}
_NOT_FLAGS = frozenset({"no_challenge_raised", "review_inconclusive"})
_RANK: dict[str, int] = {"info": 0, "review": 1, "blocking": 2}


@dataclass(frozen=True)
class ModelOutcomes:
    reviewed: int
    flagged: int
    inconclusive: int
    by_item: Mapping[str, Finding]
    """The finding each item released, by item id (a pairwise group: its lead item)."""


def build_model_outcomes(
    state: RunState,
    cfg: ReviewerConfig,
    factory: FindingFactory,
    *,
    partial_units: frozenset[str],
) -> ModelOutcomes:
    b = _Builder(state, cfg, factory, partial_units)
    pairs: dict[str, list[ItemSession]] = {}
    for item_id in sorted(state.sessions):
        session = state.sessions[item_id]
        if session.item.check_kind == "pairwise":
            pairs.setdefault(str(session.item.base_payload["comparison_finding_id"]), []).append(
                session
            )
        else:
            b.single(session)
    for group in pairs.values():
        b.pairwise(group)
    return ModelOutcomes(b.reviewed, b.flagged, b.inconclusive, b.by_item)


def owner_role(item: ReviewItem) -> str:
    """Who looks at an item's outcome: the first target's reviewer role, else procurement."""
    return next((t.reviewer_role for t in item.targets if t.reviewer_role), None) or (
        ids.PROCUREMENT_MANAGER
    )


def record_outcome(
    state: RunState,
    finding: Finding,
    *,
    item_id: str,
    check_kind: str,
    target_ids: Sequence[str],
    owner_role: str,
) -> Literal["inconclusive", "flagged", "quiet"]:
    """Release one model-lane outcome: the finding, its open item and the rule that fired. Shared
    by a fresh model outcome and an RC-14 cache hit, so both give the same envelope."""
    state.findings.append(finding)
    type_ = finding.type.rpartition(".")[2]
    if type_ == "review_inconclusive" and finding.payload.get("reason") == "model_unavailable":
        state.fired.add(ids.RC_18)
        state.open_items.append(
            open_item(
                "REVIEW_CHALLENGE",
                key=item_id,
                needed=f"A person to review {', '.join(target_ids)} ({check_kind}).",
                question="Not reviewed by the model; check this finding against its evidence.",
                finding_ids=[finding.finding_id, *target_ids],
                blocking=finding.severity == "blocking",
                owner_role=owner_role,
            )
        )
        return "inconclusive"
    if type_ == "review_inconclusive":
        state.fired.add(ids.RC_17)
        state.open_items.append(
            open_item(
                "EVIDENCE_INSUFFICIENT",
                key=item_id,
                needed=f"A decision on {', '.join(target_ids)} ({check_kind}).",
                question=("Not decided by the model: check this finding against its evidence."),
                finding_ids=[finding.finding_id, *target_ids],
                blocking=False,
                owner_role=owner_role,
            )
        )
        return "inconclusive"
    if type_ in _NOT_FLAGS:
        return "quiet"
    state.fired.add(
        ids.RC_11
        if check_kind == "pairwise"
        else ids.RC_19
        if type_ == "reviewer_disagreement"
        else ids.RC_2
    )
    state.open_items.append(
        open_item(
            "REVIEW_CHALLENGE",
            key=item_id,
            needed=f"A person to look at {', '.join(target_ids)} ({check_kind}).",
            question=(
                f"The reviewer raised {type_.replace('_', ' ')} on this finding. "
                "Does it hold against its evidence?"
            ),
            finding_ids=[finding.finding_id, *target_ids],
            blocking=finding.severity == "blocking",
            owner_role=owner_role,
        )
    )
    return "flagged"


class _Builder:
    def __init__(
        self,
        state: RunState,
        cfg: ReviewerConfig,
        factory: FindingFactory,
        partial_units: frozenset[str],
    ) -> None:
        self.state, self.cfg, self.factory, self.partial = state, cfg, factory, partial_units
        self.reviewed = self.flagged = self.inconclusive = 0
        self.by_item: dict[str, Finding] = {}

    # --- shared -------------------------------------------------------------------------------

    def _abstain(self, session: ItemSession) -> tuple[str | None, dict[str, Any]]:
        sub = session.submitted
        if session.unavailable or session.second_unavailable:
            rc18: dict[str, Any] = {
                "rule_id": ids.RC_18,
                "item": session.item.item_id,
                "first_unavailable": session.unavailable,
                "second_unavailable": session.second_unavailable,
            }
            return abstain.on_model_unavailable(
                first_unavailable=session.unavailable,
                second_unavailable=session.second_unavailable,
            ), rc18
        params: dict[str, Any] = {
            "rule_id": ids.RC_17,
            "item": session.item.item_id,
            "submitted": sub is not None,
            "verdict": None if sub is None else sub.verdict,
            "minted": len(sub.evidence_ids) if sub is not None else 0,
            "budget_cut": session.item.item_id in self.partial,
            "format_failed": session.item.item_id in self.state.format_failed,
            "second_wanted": session.second_wanted,
            "second_verdict": session.second_verdict,
            "second_cut": session.second_cut,
        }
        reason = gates.model_abstain_reason(
            submitted=params["submitted"],
            verdict=params["verdict"],
            minted=params["minted"],
            budget_cut=params["budget_cut"],
            format_failed=params["format_failed"],
            second_wanted=params["second_wanted"],
            second_verdict=params["second_verdict"],
            second_cut=params["second_cut"],
        )
        if params["format_failed"]:
            self.state.checks_run.append(
                _check(ids.FORMAT_FAILED, "fail", session.item.item_id, "flat answer schema")
            )
        return reason, params

    def _evidence(
        self, sessions: Sequence[ItemSession], params: Mapping[str, Any] | None
    ) -> list[str]:
        """The reviewer's own quotes the submissions cite, else computed RC-17 evidence."""
        cited: list[str] = []
        for s in sessions:
            if s.submitted is None:
                continue
            for e in s.submitted.evidence_ids:
                if e in s.minted and e not in cited:
                    cited.append(e)
                    self.state.evidence[e] = s.minted[e]
        if cited or params is None:
            return cited
        reason = gates.gate_reason(params)
        quote = f"{params['rule_id']} {params['item']}: {reason}"
        ev = code_evidence(GATE_CALC, params, reason, quote=quote)
        self.state.evidence[ev.evidence_id] = ev
        return [ev.evidence_id]

    def _severity(self, type_: ReviewFindingType, item: ReviewItem) -> Severity:
        target: Severity = max_severity(t.severity for t in item.targets)
        return severity_for(type_, target, self.cfg.severity_map)

    def _role(self, item: ReviewItem) -> str:
        return owner_role(item)

    def _emit(
        self,
        type_: ReviewFindingType,
        payload: dict[str, Any],
        item: ReviewItem,
        *,
        statement: str,
        evidence_ids: list[str],
        target_ids: Sequence[str],
        trials: int = 1,
        agree: bool = False,
        reason: str | None = None,
        checker_label: Any = None,
        severity_cap: Severity | None = None,
    ) -> Finding:
        severity = self._severity(type_, item)
        if severity_cap is not None and _RANK[severity] > _RANK[severity_cap]:
            severity = severity_cap
        finding = self.factory.build(
            type_,
            {**payload, "heterogeneity": self.state.heterogeneity},
            statement=statement,
            severity=severity,
            confidence=confidence_for(
                "model",
                trials=trials,
                trials_agree=agree,
                heterogeneity=self.state.heterogeneity,
                checker_label=checker_label,
                inconclusive_reason=reason,
                cap_band=self.cfg.cap_band,
            ),
            evidence_ids=evidence_ids,
            target_finding_ids=target_ids,
            reviewer_role=self._role(item),
        )
        outcome = record_outcome(
            self.state,
            finding,
            item_id=item.item_id,
            check_kind=item.check_kind,
            target_ids=target_ids,
            owner_role=self._role(item),
        )
        self.by_item[item.item_id] = finding
        self.reviewed += 1
        if outcome == "inconclusive":
            self.inconclusive += 1
        elif outcome == "flagged":
            self.flagged += 1
        return finding

    # --- single items (target kinds, memo line, consistency) ---------------------------------

    def single(self, session: ItemSession) -> None:
        item, sub = session.item, session.submitted
        reason, params = self._abstain(session)
        if reason is not None and item.check_kind in ("consistency", "memo_line"):
            self._unsettled(item, reason)
            return
        base = dict(item.base_payload)
        targets = item.target_ids
        if reason is not None or sub is None:
            assert reason is not None
            payload = {
                **base,
                "reason": reason,
                "verdicts_seen": _seen(session),
            }
            if sub is not None:
                payload["rubric_item"] = sub.rubric_item
            self._emit(
                "review_inconclusive",
                payload,
                item,
                statement=f"Not decided for {', '.join(targets)} ({item.check_kind}): {reason}.",
                evidence_ids=self._evidence([session], params),
                target_ids=targets,
                reason=reason,
            )
            return
        type_ = finding_type_for(item.check_kind, sub.verdict, sub.answers)
        payload = self._judged(item, sub, type_, base)
        trials = len(payload.get("trial_verdicts", [])) or 1
        if session.second_wanted:
            payload["trial_verdicts"] = _seen(session)
            payload["self_consistency"] = Decimal(1)  # both trials map to the same verdict
            trials = 2
        signal = self._signal(session)
        if signal is not None and type_ != "review_inconclusive":
            payload["second_signal"] = signal
            if second_signal.disagrees(sub.verdict, signal["label"]):
                self._disagreement(session, sub, base, signal, trials)
                return
        self._emit(
            type_,
            payload,
            item,
            statement=_statement(type_, item, sub),
            evidence_ids=self._evidence([session], None),
            target_ids=targets,
            trials=trials,
            agree=trials >= 2,
            checker_label=None if signal is None else signal["label"],
        )

    def _signal(self, session: ItemSession) -> dict[str, Any] | None:
        """The SecondSignal payload (RC-19/RC-20) when the checker was consulted."""
        run = session.signal
        if run is None:
            return None
        return {
            "checker_id": run.checker_id,
            "family": run.family,
            "label": run.label,
            "raw_score": run.raw_score,
            "claim_sentences": run.sentences,
        }

    def _disagreement(
        self,
        session: ItemSession,
        sub: Submitted,
        base: dict[str, Any],
        signal: dict[str, Any],
        trials: int,
    ) -> None:
        """RC-19: the checker's label differs from the verdict. The verdict is shown, never
        changed; the finding's severity is capped at `severity.reviewer_disagreement_rc19` (D-6)
        and the checker creates no other flag (no `source_mismatch`)."""
        item = session.item
        payload = {
            **base,
            "reviewer_verdict": sub.verdict,
            "checker_label": signal["label"],
            "second_signal": signal,
            "rule_id": ids.RC_19,
            "rubric_item": sub.rubric_item,
            "trial_verdicts": _seen(session),
        }
        self.state.fired.add(ids.RC_19)
        self._emit(
            "reviewer_disagreement",
            payload,
            item,
            statement=(
                f"The reviewer found {sub.verdict.replace('_', ' ')} for "
                f"{', '.join(item.target_ids)}; the checker labelled it {signal['label']}. "
                "A person decides."
            ),
            evidence_ids=self._evidence([session], None),
            target_ids=item.target_ids,
            trials=trials,
            agree=trials >= 2,
            checker_label=signal["label"],
            severity_cap=self.cfg.settings["severity.reviewer_disagreement_rc19"],
        )

    def _judged(
        self, item: ReviewItem, sub: Submitted, type_: ReviewFindingType, base: dict[str, Any]
    ) -> dict[str, Any]:
        if item.check_kind == "consistency":
            return {
                **base,
                "verdict": sub.verdict,
                "rubric_item": sub.rubric_item,
                "trial_verdicts": [sub.verdict],
            }
        payload: dict[str, Any] = {
            **base,
            "verdict": sub.verdict,
            "rubric_item": sub.rubric_item,
            "statement_answers": dict(sub.answers),
            "trial_verdicts": [sub.verdict],
            "lane": "model",
        }
        if type_ == "equivalence_unsupported":
            cause = _CAUSE.get(sub.rubric_item, "category_mismatch")
            payload["cause"] = cause
            payload["sides_cited"] = {"left": True, "right": cause != "one_side_uncited"}
        return payload

    def _unsettled(self, item: ReviewItem, reason: str) -> None:
        self.state.checks_run.append(
            _check(
                "R-CC-1" if item.check_kind == "consistency" else "R-CC-2",
                "skipped",
                item.item_id,
                f"model released no verdict ({reason})",
            )
        )
        self.state.open_items.append(
            open_item(
                "REVIEW_CHALLENGE",
                key=item.item_id,
                needed=f"A person to compare {', '.join(item.target_ids)}.",
                question=(
                    "Not decided by the model: do these findings agree? "
                    "Check each against its evidence."
                ),
                finding_ids=item.target_ids,
                blocking=True,
                owner_role=ids.PROCUREMENT_MANAGER,
            )
        )
        self.state.fired.add(ids.RC_18 if reason == "model_unavailable" else ids.RC_17)
        self.inconclusive += 1

    # --- pairwise -----------------------------------------------------------------------------

    def pairwise(self, group: list[ItemSession]) -> None:
        group = sorted(group, key=lambda s: (s.item.order, s.item.trial_no))
        lead = group[0].item
        base = {k: v for k, v in lead.base_payload.items()}
        comparison = str(base["comparison_finding_id"])
        reasons = [(s, *self._abstain(s)) for s in group]
        # RC-18 first: an order the model never answered outranks an RC-17 reason of another
        reasons.sort(key=lambda r: r[1] != "model_unavailable")
        blocked = next(((s, r, p) for s, r, p in reasons if r is not None), None)
        ab: list[Verdict] = [
            s.submitted.verdict for s in group if s.submitted and s.item.order == "ab"
        ]
        ba: list[Verdict] = [
            s.submitted.verdict for s in group if s.submitted and s.item.order == "ba"
        ]
        if blocked is not None:
            _, reason, params = blocked
            assert reason is not None
            self._emit(
                "review_inconclusive",
                {
                    "check_kind": "pairwise",
                    "rubric_version": base["rubric_version"],
                    "target_specialist": base["target_specialist"],
                    "target_type": base["target_type"],
                    "target_subject_key": base["target_subject_key"],
                    "target_output_hash": base["target_output_hash"],
                    "reason": reason,
                    "verdicts_seen": [*ab, *ba],
                },
                lead,
                statement=f"Pairwise comparison {comparison} not decided: {reason}.",
                evidence_ids=self._evidence(group, params),
                target_ids=[comparison],
                trials=len(group),
                reason=reason,
            )
            return
        flip, verdict = apply_orders(ab, ba)
        pair_payload = {
            **base,
            "order_verdicts": {"ab": ab[0], "ba": ba[0]},
            "trial_verdicts": [*ab, *ba],
            "flip": flip,
            "rubric_item": group[0].submitted.rubric_item if group[0].submitted else None,
        }
        evidence = self._evidence(group, None)
        if flip or verdict is None:
            self._emit(
                "pairwise_order_flip",
                pair_payload,
                lead,
                statement=f"Pairwise comparison {comparison} changed with the order of the sides.",
                evidence_ids=evidence,
                target_ids=[comparison],
                trials=len(group),
            )
            return
        question = lead.question
        type_ = finding_type_for("pairwise", verdict, {}, question, order_verdicts=[*ab, *ba])
        sub = group[0].submitted
        assert sub is not None
        if type_ == "no_challenge_raised":
            payload = pair_payload
        elif type_ == "review_inconclusive":
            payload = {k: base[k] for k in _BASE_KEYS} | {
                "reason": "cannot_assess",
                "verdicts_seen": [*ab, *ba],
                "rubric_item": sub.rubric_item,
            }
        else:
            payload = {k: base[k] for k in _BASE_KEYS} | {
                "verdict": verdict,
                "rubric_item": sub.rubric_item,
                "statement_answers": dict(sub.answers),
                "lane": "model",
            }
            if type_ == "equivalence_unsupported":
                payload["cause"] = _CAUSE.get(sub.rubric_item, "category_mismatch")
                payload["sides_cited"] = {"left": True, "right": True}
        self._emit(
            type_,
            payload,
            lead,
            statement=_statement(type_, lead, sub),
            evidence_ids=evidence,
            target_ids=[comparison],
            trials=len(group),
            agree=True,
            reason="cannot_assess" if type_ == "review_inconclusive" else None,
        )


_BASE_KEYS = (
    "check_kind",
    "rubric_version",
    "target_specialist",
    "target_type",
    "target_subject_key",
    "target_output_hash",
)


def _statement(type_: ReviewFindingType, item: ReviewItem, sub: Submitted) -> str:
    targets = ", ".join(item.target_ids)
    if type_ == "no_challenge_raised":
        return f"No challenge raised on {targets} ({item.check_kind})."
    if type_ == "review_inconclusive":
        return f"Not decided for {targets} ({item.check_kind}): cannot_assess."
    what = type_.replace("_", " ").capitalize()
    return f"{what} on {targets} ({item.check_kind}, {sub.rubric_item})."


def _seen(session: ItemSession) -> list[str]:
    """Verdicts of the trials that ran, first then second (`verdicts_seen` / `trial_verdicts`)."""
    seen = [] if session.submitted is None else [session.submitted.verdict]
    if session.second_verdict is not None:
        seen.append(session.second_verdict)
    return seen


def memo_sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _check(check_id: str, result: Any, location: str, message: str) -> CheckRun:
    return CheckRun(check_id=check_id, result=result, location=location, message=message)
