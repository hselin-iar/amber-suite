"""RC-13 code compare per registry field and RC-3 type choice (§P.3.3, §P.3.4) — pure.

All pairs of one field are judged together (one finding per field per envelope, §P.2.5): any
`mismatch` with no unclear pair -> `cross_specialist_inconsistency` (lane code, no model call);
all `equal` -> `no_challenge_raised`; otherwise the field needs the model unit R-CC-1."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from amber.core.contract.tasks.reviewer import CodeResult, ReviewFindingType
from amber.specialists.reviewer.consistency.registry import ConsistencyRow
from amber.specialists.reviewer.models import PairResult

__all__ = ["FieldOutcome", "code_compare"]


@dataclass(frozen=True)
class FieldOutcome:
    row: ConsistencyRow
    code_result: CodeResult
    finding_type: ReviewFindingType | None
    """None: needs a model unit (R-CC-1), no code-lane finding."""
    pairs: tuple[PairResult, ...]


def code_compare(row: ConsistencyRow, pairs: Sequence[PairResult]) -> FieldOutcome:
    if not pairs:
        raise ValueError(f"{row.key}: no pairs to judge")
    codes = {p.code_result for p in pairs}
    if codes == {"equal"}:
        return FieldOutcome(row, "equal", "no_challenge_raised", tuple(pairs))
    if "needs_interpretation" not in codes and row.on_mismatch is not None:
        return FieldOutcome(row, "mismatch", row.on_mismatch, tuple(pairs))
    return FieldOutcome(row, "needs_interpretation", None, tuple(pairs))
