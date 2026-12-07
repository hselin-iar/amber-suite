"""One model answer for one item, outside the agent loop (DOC3-RC §P.3.8 pipeline call, §P.3.5
second trial). Builds the messages from the item's prompt file and asks `ctx.llm` for the flat
answer schema of the check kind.

Cloud models answer in one structured call. A LOCAL `reviewer` alias answers in two steps (§P.4):
step A is free text under `rv_core_local`, step B formats it with `rv_format` and the flat schema,
both with the gateway's own two-step off so `rv_format` is the formatting prompt. The second trial
is always a single call (`single=True`): flat schema, the gateway's two-step for local models.
Every call is charged to the unit budget (tokens, cost; `tools` for the second trial).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from amber.core.agent import Prompt
from amber.core.contract.registries import RoleAlias
from amber.core.contract.tasks.reviewer import CheckKind
from amber.core.llm import SchemaInvalid
from amber.specialists.reviewer import ids, prompts
from amber.specialists.reviewer.flat import answers_from_flat, flat_model
from amber.specialists.reviewer.models import ItemSession, ReviewItem, Span
from amber.specialists.reviewer.rubric import Rubric
from amber.specialists.reviewer.tools import item_brief, statement_lines

if TYPE_CHECKING:
    from amber.core.specialist import RunContext

_LOG = logging.getLogger(__name__)

__all__ = ["Answer", "ask", "fixed_prompt_chars", "prompt_id_for", "user_text"]

_KIND_PROMPT: dict[str, str] = {
    "pairwise": prompts.PAIRWISE,
    "consistency": prompts.CONSISTENCY,
    "memo_line": prompts.MEMO,
}


def prompt_id_for(kind: CheckKind, *, local: bool) -> str:
    """The item prompt of a check kind (`rv_core` / `rv_core_local` for the target kinds)."""
    return _KIND_PROMPT.get(kind, prompts.CORE_LOCAL if local else prompts.CORE)


def fixed_prompt_chars(session: ItemSession, rubric: Rubric, *, local: bool) -> int:
    """Characters of an item's prompt other than its spans: the item prompt's system text, the
    claim/memo blocks and the statements (the private span budget's `prompt_estimate`)."""
    system = _system(_item_prompt(session.item, local=local))
    return len(system) + len(item_brief(session, rubric, order=[]))


def _compared(item: ReviewItem) -> str:
    rows: list[str] = []
    for c in item.base_payload.get("compared", []):
        unit = f" {c.get('unit')}" if c.get("unit") else ""
        basis = f" basis {json.dumps(c.get('basis'), sort_keys=True)}" if c.get("basis") else ""
        rows.append(f"{c.get('finding_id')}: {c.get('field')}={c.get('value')}{unit}{basis}")
    return "; ".join(rows)


def user_text(
    prompt: Prompt,
    session: ItemSession,
    rubric: Rubric,
    *,
    order: Sequence[Span] | None = None,
    tools: int = 0,
) -> str:
    item = session.item
    return prompts.fill(
        prompts.section(prompt, "USER"),
        {
            "item": item_brief(session, rubric, order=list(order) if order is not None else None),
            "check_kind": item.check_kind,
            "rubric_version": rubric.version,
            "statements": statement_lines(rubric, item.check_kind),
            "tools": tools,
            "rationale_words": ids.RATIONALE_MAX_WORDS,
            "question": item.question or "",
            "compared": _compared(item),
        },
    )


def _system(prompt: Prompt, name: str = "SYSTEM") -> str:
    return prompts.fill(prompts.section(prompt, name), {"rationale_words": ids.RATIONALE_MAX_WORDS})


@dataclass(frozen=True)
class Answer:
    """A parsed flat answer, or `format_failed` (the schema failed after the gateway's repair)."""

    answers: dict[str, Any]
    evidence_ids: list[str]
    rationale: str
    prompts: tuple[Prompt, ...]
    format_failed: bool = False


async def ask(
    session: ItemSession,
    rubric: Rubric,
    ctx: RunContext,
    *,
    order: Sequence[Span] | None = None,
    single: bool = False,
    purpose: str = "reviewer.answer",
) -> Answer:
    item = session.item
    role = RoleAlias.REVIEWER
    local = ctx.llm.runtime(role).location == "LOCAL"
    model = flat_model(rubric, item.check_kind)
    if single:
        # the second trial: the item's user text, the STATEMENTS_ONLY system text, one call
        core, item_prompt = prompts.PROMPTS.get(prompts.CORE), _item_prompt(item, local=False)
        used: tuple[Prompt, ...] = (core, item_prompt)
        messages = [
            {"role": "system", "content": _system(core, "STATEMENTS_ONLY")},
            {"role": "user", "content": user_text(item_prompt, session, rubric, order=order)},
        ]
        return await _structured(
            ctx, messages, model, used, purpose, rubric=rubric, item=item, charge_tool=True
        )
    left = ctx.budget.remaining().tools
    item_prompt = _item_prompt(item, local=local)
    messages = [
        {"role": "system", "content": _system(item_prompt)},
        {
            "role": "user",
            "content": user_text(item_prompt, session, rubric, order=order, tools=left),
        },
    ]
    if not local:
        return await _structured(
            ctx, messages, model, (item_prompt,), purpose, rubric=rubric, item=item
        )
    notes = await ctx.llm.chat(
        role,
        messages,
        ctx=ctx,
        purpose=f"{purpose}.step_a",
        prompt_version=item_prompt.tag,
        two_step=False,
    )
    _charge(ctx, notes)
    fmt = prompts.PROMPTS.get(prompts.FORMAT)
    convo = [
        {"role": "system", "content": _system(fmt)},
        {
            "role": "user",
            "content": prompts.fill(
                prompts.section(fmt, "USER"),
                {
                    "answer_text": notes.text or "",
                    "statements": statement_lines(rubric, item.check_kind),
                },
            ),
        },
    ]
    return await _structured(
        ctx, convo, model, (item_prompt, fmt), f"{purpose}.step_b", rubric=rubric, item=item
    )


def _item_prompt(item: ReviewItem, *, local: bool) -> Prompt:
    return prompts.PROMPTS.get(prompt_id_for(item.check_kind, local=local))


def _charge(ctx: RunContext, result: Any, *, tools: int = 0) -> None:
    ctx.budget.charge(
        tools=tools, tokens=result.tokens_in + result.tokens_out, cost=result.cost_estimate
    )


async def _structured(
    ctx: RunContext,
    messages: list[dict[str, Any]],
    model: Any,
    used: tuple[Prompt, ...],
    purpose: str,
    *,
    rubric: Rubric,
    item: ReviewItem,
    charge_tool: bool = False,
) -> Answer:
    try:
        result = await ctx.llm.chat(
            RoleAlias.REVIEWER,
            messages,
            response_schema=model,
            ctx=ctx,
            purpose=purpose,
            prompt_version="+".join(sorted(p.tag for p in used)),
            two_step=None if charge_tool else False,
        )
    except SchemaInvalid as exc:
        _LOG.warning("reviewer answer for %s did not fit its schema: %s", item.check_kind, exc)
        if charge_tool:
            ctx.budget.charge(tools=1)
        return Answer({}, [], "", used, format_failed=True)
    _charge(ctx, result, tools=1 if charge_tool else 0)
    parsed = dict(result.parsed or {})
    return Answer(
        answers=dict(answers_from_flat(rubric, item.check_kind, parsed)),
        evidence_ids=[str(e) for e in parsed.get("evidence_ids", [])],
        rationale=str(parsed.get("rationale", "")),
        prompts=used,
    )
