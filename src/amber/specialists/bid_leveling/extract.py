"""Reading one bidder's documents for an equipment class outside the closed set (`other`).

The fixed pipeline's heuristics (every money line is a price line, every synonym hit an exclusion)
are not safe on an arbitrary quote, and an open tool loop spends the unit's tool cap before the
code steps run. Here one structured question points at numbered lines and clauses; code checks each
amount is printed on its line, cites it, and records it through the same tools.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import Field

from amber.core.agent import UnitState
from amber.core.contract import OpenModel
from amber.core.contract.envelope import CheckRun
from amber.core.contract.ids import canonical_json
from amber.core.contract.registries import RoleAlias
from amber.core.contract.tasks.bid_leveling import BidLineKind, Polarity, TaxonomyCode
from amber.core.specialist import RunContext
from amber.specialists.bid_leveling.config import BlConfig
from amber.specialists.bid_leveling.models import ClauseRec
from amber.specialists.bid_leveling.prompts import BID_LEVELING_PROMPTS

__all__ = ["BidReading", "Line", "read_bid"]


class _Price(OpenModel):
    line: int
    amount: str
    kind: BidLineKind = "price_line"
    is_total: bool = False


class _Term(OpenModel):
    clause: int
    code: TaxonomyCode
    polarity: Polarity


class BidReading(OpenModel):
    prices: list[_Price] = Field(default_factory=list[_Price])
    terms: list[_Term] = Field(default_factory=list[_Term])


@dataclass(frozen=True)
class Line:
    document_id: str
    page: int
    text: str


async def read_bid(
    ctx: RunContext,
    unit_state: UnitState,
    cfg: BlConfig,
    lines: Sequence[Line],
    clauses: Sequence[ClauseRec],
) -> BidReading:
    if not lines or ctx.budget.exhausted:
        unit_state.checks_run.append(
            CheckRun(
                check_id="BL-READ",
                result="skipped",
                location=unit_state.unit_id,
                message="no readable bid text" if not lines else "budget spent before reading",
            )
        )
        return BidReading()
    prompt = BID_LEVELING_PROMPTS.get("bl_read_bid")
    unit_state.prompts.append(prompt)
    body = {
        "codes": {code: list(entry.phrases)[:4] for code, entry in sorted(cfg.synonyms.items())},
        "lines": [{"line": n, "text": ln.text} for n, ln in enumerate(lines, start=1)],
        "clauses": [{"clause": n, "text": c.text} for n, c in enumerate(clauses, start=1)],
    }
    result = await ctx.llm.chat(
        RoleAlias.MID,
        [
            {"role": "system", "content": prompt.text},
            {"role": "user", "content": canonical_json(body)},
        ],
        response_schema=BidReading,
        ctx=ctx,
        purpose="agent.pass2",
        prompt_version=prompt.tag,
    )
    ctx.budget.charge(tokens=result.tokens_in + result.tokens_out, cost=result.cost_estimate)
    return BidReading.model_validate(result.parsed)
