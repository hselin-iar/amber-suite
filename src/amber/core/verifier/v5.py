"""V5 hook: judgment claims go to the reviewer/checker (DOC3-overall §3.4).

Only the hook lives here. `verify()` never calls it and specialists never call it inline: the
agent loop (core/agent/loop.py) sends each judgment claim that passed V1-V4 through
`check_judgment`, and the coordinator may route claims to the reviewer (A10) through a registered
hook. With no hook registered, the default is the `checker` CPU service via `ctx.llm.check`
(CR-DOC3-reviewer_challenger-01). Extraction claims never reach V5.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from amber.core.contract.evidence import Evidence
from amber.core.llm.errors import LlmError

if TYPE_CHECKING:
    from amber.core.specialist import RunContext

__all__ = [
    "V5Hook",
    "V5Outcome",
    "check_judgment",
    "clear_v5_hook",
    "register_v5_hook",
    "v5_hook",
]

V5Hook = Callable[[str, list[Evidence]], Any]
"""(claim statement, cited evidence) -> the reviewer's or checker's judgment: a label
("supported"/"unsupported") or an object with `.label`; sync or async."""

_hook: V5Hook | None = None


def register_v5_hook(hook: V5Hook) -> None:
    global _hook
    if _hook is not None and _hook is not hook:
        raise ValueError("a V5 hook is already registered")
    _hook = hook


def v5_hook() -> V5Hook | None:
    return _hook


def clear_v5_hook() -> None:
    """Tests only."""
    global _hook
    _hook = None


@dataclass(frozen=True)
class V5Outcome:
    result: Literal["pass", "fail", "skipped"]
    message: str


def _label(answer: Any) -> str:
    label = answer if isinstance(answer, str) else getattr(answer, "label", None)
    return str(label or "")


async def check_judgment(
    statement: str, evidence: Sequence[Evidence], ctx: RunContext
) -> V5Outcome:
    """V5 for one judgment claim that passed V1-V4. `skipped` when no checker is reachable (the
    claim keeps its V1-V4 result; the skip is recorded in checks_run)."""
    quotes = [e for e in evidence if e.quote]
    if not quotes:
        return V5Outcome("skipped", "V5 skipped: no quoted evidence to check against")
    hook = _hook
    try:
        if hook is not None:
            answer = hook(statement, list(quotes))
            if inspect.isawaitable(answer):
                answer = await answer
        else:
            evidence_text = "\n".join(e.quote for e in quotes)
            answer = await ctx.llm.check(statement, evidence_text, ctx=ctx)
    except LlmError as exc:
        return V5Outcome("skipped", f"V5 skipped: {exc.code.value}: {exc}"[:300])
    label = _label(answer)
    if label == "supported":
        return V5Outcome("pass", "V5 checker: supported")
    if label == "unsupported":
        return V5Outcome("fail", "V5 checker: the evidence does not support the claim")
    return V5Outcome("skipped", f"V5 skipped: unreadable checker answer {label!r}")
