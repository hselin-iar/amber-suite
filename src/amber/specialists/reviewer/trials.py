"""The second trial (DOC3-RC §P.3.5, RC-17): one shuffled call, no tools, no loop.

`second_trial` asks the same statements over the item's spans in the order
`shuffle_spans(seed=sha256(correlation_id, item_id))`, through exactly one `ctx.llm.chat` call
(flat schema; the gateway's two-step for a local model), charged one tool call plus its tokens
against the item's budget. It returns the mapped trial; it never decides the final verdict and
never asks again (there is no third trial: §S.3 "no think-again loop"). `post_core` compares the
two trials (RC-17 wiring, sub-PR 10c).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from amber.core.agent import Prompt
from amber.core.contract.tasks.reviewer import RubricItemId, StatementAnswer, Verdict
from amber.specialists.reviewer.asking import ask
from amber.specialists.reviewer.domain.spans import shuffle_spans
from amber.specialists.reviewer.models import ItemSession
from amber.specialists.reviewer.rubric import Rubric
from amber.specialists.reviewer.tools import start_trial

if TYPE_CHECKING:
    from amber.core.specialist import RunContext

__all__ = ["Trial", "second_trial", "trial_seed"]


@dataclass(frozen=True)
class Trial:
    """One mapped trial; `verdict` None when its answer failed the flat schema."""

    verdict: Verdict | None
    rubric_item: RubricItemId | None
    answers: dict[RubricItemId, StatementAnswer]
    evidence_ids: list[str]
    seed: str
    prompts: tuple[Prompt, ...]


def trial_seed(correlation_id: str, item_id: str) -> str:
    return hashlib.sha256(f"{correlation_id}\x1f{item_id}".encode()).hexdigest()


async def second_trial(session: ItemSession, rubric: Rubric, ctx: RunContext) -> Trial:
    seed = trial_seed(ctx.request.correlation_id, session.item.item_id)
    order = shuffle_spans(session.item.spans, seed)
    start_trial(session)  # private: the second trial has its own span budget
    answer = await ask(session, rubric, ctx, order=order, single=True, purpose="reviewer.trial2")
    if answer.format_failed:
        return Trial(None, None, {}, [], seed, answer.prompts)
    verdict, item = rubric.map_answers(
        session.item.check_kind, answer.answers, unit_incompatible=session.incompatible
    )
    known = {s.evidence_id for s in session.item.spans} | set(session.minted)
    return Trial(
        verdict,
        item,
        dict(answer.answers),
        [e for e in answer.evidence_ids if e in known],
        seed,
        answer.prompts,
    )
