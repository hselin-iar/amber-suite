"""Checker calls for the second signal (§P.3.5 post_core step 4; RC-19/RC-20).

The only module that calls the checker, and only through `ctx.llm.check` (the gateway applies
the egress check). A stopped service or a denied egress never fails the review: the signal
becomes `n/a` and the reason is logged (§P.6).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from amber.core.contract.envelope import ErrorItem
from amber.core.contract.registries import ErrorCode, RoleAlias
from amber.core.contract.tasks.reviewer import CheckerLabel
from amber.core.llm import EgressDenied, LlmError, ModelUnavailable
from amber.core.specialist import RunContext
from amber.specialists.reviewer.rules import second_signal

__all__ = ["CheckerRun", "check_claims"]


@dataclass(frozen=True)
class CheckerRun:
    label: CheckerLabel
    checker_id: str
    family: str
    raw_score: float | None
    sentences: int
    calls: int
    reason: str | None = None
    error: ErrorItem | None = None


async def check_claims(
    sentences: Sequence[str], evidence_text: str, ctx: RunContext, *, max_calls: int
) -> CheckerRun:
    """One `ctx.llm.check` per sentence, at most `max_calls` (`checker_max_calls_per_target`)."""
    try:
        model = ctx.llm.runtime(RoleAlias.CHECKER)
    except (LlmError, KeyError) as exc:
        return CheckerRun("n/a", "none", "none", None, len(sentences), 0, f"no checker: {exc}")
    checker_id, family = model.model_id, model.family or "unknown"
    labels: list[CheckerLabel] = []
    scores: list[float] = []
    calls = 0
    for claim in list(sentences)[:max_calls]:
        calls += 1
        try:
            out = await ctx.llm.check(claim, evidence_text, ctx=ctx)
        except EgressDenied as exc:
            error = ErrorItem(
                code=ErrorCode.EGRESS_DENIED,
                message=f"checker call denied: {exc}",
                field="second_signal",
                retryable=False,
            )
            return CheckerRun(
                "n/a", checker_id, family, None, len(sentences), calls, "egress_denied", error
            )
        except ModelUnavailable:
            return CheckerRun(
                "n/a", checker_id, family, None, len(sentences), calls, "checker_down"
            )
        labels.append(out.label)
        scores.append(out.score)
    if len(sentences) > max_calls:
        labels.append("n/a")  # a sentence left unchecked leaves the signal open
    label = second_signal.combine(labels)
    return CheckerRun(
        label, checker_id, family, min(scores) if scores else None, len(sentences), calls
    )
