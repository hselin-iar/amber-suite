"""Task sizing: `size(request) -> small | medium | large` (DOC3-overall §3.8; DOC2-overall §2.4).

Size is computed in code, never chosen by a model. In order:
1. `request.options.size_hint` (Amber's explicit hint, L-7);
2. a plan template's size (`suite.assess_package` is Large);
3. a tool's size rule from `SIZE_RULES` (the reviewer rule below; specialists' DOC3s name theirs);
4. the tool's `ToolEntry.size_default`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

from amber.core.contract.base import TaskSize
from amber.core.contract.envelope import Request
from amber.core.coordinator.plans import PlanTemplate
from amber.core.specialist import ToolEntry

__all__ = ["SIZE_RULES", "SizeRule", "register_size_rule", "reviewer_review_findings", "size"]

SizeRule = Callable[[Request], TaskSize]

SIZE_RULES: dict[str, SizeRule] = {}
"""tool name ("<prefix>.<verb>_<object>") -> size rule."""


def register_size_rule(tool: str, rule: SizeRule) -> None:
    existing = SIZE_RULES.get(tool)
    if existing is not None and existing is not rule:
        raise ValueError(f"size rule for {tool!r} already registered")
    SIZE_RULES[tool] = rule


def reviewer_review_findings(request: Request) -> TaskSize:
    """`review_findings`: <=3 targets small, <=10 medium, else large.
    Basis: DOC3-reviewer_challenger §P.2.2 size mapping and §P.12 (the `max_targets` budgets)."""
    targets: object = request.task.get("target_finding_ids")
    n = len(cast(list[object], targets)) if isinstance(targets, list) else 0
    if n <= 3:
        return "small"
    if n <= 10:
        return "medium"
    return "large"


def _small(request: Request) -> TaskSize:
    return "small"


register_size_rule("reviewer.review_findings", reviewer_review_findings)
register_size_rule("reviewer.check_consistency", _small)
register_size_rule("reviewer.challenge_pairwise", _small)


def size(
    request: Request,
    *,
    tool: str,
    entry: ToolEntry | None = None,
    template: PlanTemplate | None = None,
) -> TaskSize:
    if request.options.size_hint is not None:
        return request.options.size_hint
    if template is not None:
        return template.size
    rule = SIZE_RULES.get(tool)
    if rule is not None:
        return rule(request)
    return entry.size_default if entry is not None else "small"
