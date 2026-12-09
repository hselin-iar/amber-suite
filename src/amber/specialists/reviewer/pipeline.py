"""Pipeline mode (DOC3-RC §P.3.8, ablation A9): the same six tools in a fixed order per item.

`get_finding` on each target -> `read_page` on every cited page (no window) -> `convert_units`
iff the item's values carry different units -> `quote_span` on each producer quote -> one model
call answering every statement of the kind (`asking.ask`) -> `submit_verdict`.

The number of pages and quotes differs per item, so the order is one code step (`review_item`)
that calls the unit's ToolSet through `ToolSet.call`: every call is charged, traced and refused
exactly as in agentic mode, and `BudgetExhausted` ends the unit `partial`. In agentic mode the
step does nothing: the model made the tool calls and `submit_verdict` already recorded the answer.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from amber.core.agent import PipelineSpec, Step, UnitState
from amber.core.tools import BudgetExhausted
from amber.specialists.reviewer import ids
from amber.specialists.reviewer.asking import ask
from amber.specialists.reviewer.models import ItemSession, RunState
from amber.specialists.reviewer.tools import build_toolset

if TYPE_CHECKING:
    from amber.core.specialist import RunContext

__all__ = ["PIPELINES", "REVIEW_STEP", "pipeline_tool_count", "review_item"]

REVIEW_STEP = "review_item"


def _unit_conversions(session: ItemSession) -> list[dict[str, str]]:
    """`convert_units` args when the item's values carry two or more different units."""
    seen: list[tuple[str, str]] = []
    for t in session.item.targets:
        for v in t.values:
            usable = v.unit and isinstance(v.value, int | float | str) and str(v.value).strip()
            if usable and all(u != v.unit for _, u in seen):
                seen.append((str(v.value), str(v.unit)))
    if len(seen) < 2:
        return []
    value, unit = seen[0]
    return [{"value": value, "from_unit": unit, "to_unit": other} for _, other in seen[1:]]


def pipeline_tool_count(session: ItemSession) -> int:
    """Exact tool calls needed for `review_item` on `session` in pipeline mode."""
    item = session.item
    pages = len({(s.document_id, s.page) for s in item.spans})
    conversions = len(_unit_conversions(session))
    return len(item.targets) + pages + conversions + len(item.spans) + 1


async def review_item(ctx: RunContext, unit: UnitState) -> dict[str, Any] | None:
    if ctx.mode != "pipeline":
        return None
    run = unit.data
    assert isinstance(run, RunState)
    assert run.rubric is not None
    session = run.sessions[unit.unit_id]
    item = session.item
    tools = build_toolset(session, run.rubric)
    for t in item.targets:
        await tools.call(ids.T_GET_FINDING, {"finding_id": t.finding_id}, ctx)
    for doc, page in sorted({(s.document_id, s.page) for s in item.spans}):
        await tools.call(ids.T_READ_PAGE, {"document_id": doc, "page_no": page}, ctx)
    for args in _unit_conversions(session):
        await tools.call(ids.T_CONVERT_UNITS, args, ctx)
    for span in item.spans:
        await tools.call(
            ids.T_QUOTE_SPAN,
            {"document_id": span.document_id, "page_no": span.page, "quote": span.quote},
            ctx,
        )
    if ctx.budget.exhausted:
        raise BudgetExhausted(f"no budget left to ask about item {item.item_id}")
    answer = await ask(session, run.rubric, ctx, purpose="reviewer.pipeline")
    unit.prompts.extend(answer.prompts)
    if answer.format_failed:
        run.format_failed.add(item.item_id)
        return {"item_id": item.item_id, "format_failed": True}
    own = [session.minted_for.get(e, e) for e in answer.evidence_ids]
    chosen = [e for e in dict.fromkeys(own) if e in session.minted]
    if not chosen:
        chosen = list(session.minted)
    result = await tools.call(
        ids.T_SUBMIT_VERDICT,
        {
            "target_finding_id": item.targets[0].finding_id,
            "check_kind": item.check_kind,
            "answers": answer.answers,
            "evidence_ids": chosen[: ids.FLAT_EVIDENCE_MAX],
            "rationale": answer.rationale,
        },
        ctx,
    )
    return result.model_dump(mode="json")


_SPEC = PipelineSpec(steps=(Step(REVIEW_STEP, review_item),))

PIPELINES: dict[str, PipelineSpec] = {
    ids.REVIEW_FINDINGS: _SPEC,
    ids.CHECK_CONSISTENCY: _SPEC,
    ids.CHALLENGE_PAIRWISE: _SPEC,
}
