"""`compare_pair` (§P.3.3, RC-13) — pure.

1. basis first: every basis field must be present and equal on both sides, else
   `needs_interpretation` with `basis_differs`; 2. a non-scalar value -> `needs_interpretation`;
3. exact for enums, ids and dates, numbers within the tolerance, names by the name bands;
4. a side with several values is compared value by value: all equal -> `equal`, a mismatch and no
   unclear pair -> `mismatch`, otherwise `needs_interpretation`; 5. `interpret_only` rows never
   produce a code `mismatch` (it becomes `needs_interpretation`).
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from amber.core.contract.tasks.reviewer import CodeResult, Tolerance
from amber.core.domain import name_match
from amber.specialists.reviewer.consistency.registry import ConsistencyRow
from amber.specialists.reviewer.domain.normalise import normalise
from amber.specialists.reviewer.domain.units import Incompatible, convert
from amber.specialists.reviewer.models import Extracted, PairResult

__all__ = ["compare_pair", "compare_values"]


def _basis_differs(a: Extracted, b: Extracted) -> list[str]:
    out: list[str] = []
    for name in sorted(set(a.basis) | set(b.basis)):
        va = sorted(str(normalise("enum", x).value) for x in a.basis.get(name, []))
        vb = sorted(str(normalise("enum", x).value) for x in b.basis.get(name, []))
        if not va or not vb or va != vb:
            out.append(name)
    return out


def _one(
    row: ConsistencyRow,
    x: Any,
    y: Any,
    *,
    unit_a: str | None,
    unit_b: str | None,
    tol: Tolerance | None,
    name_bands: tuple[Decimal, Decimal],
    redirects: Mapping[str, str] | None,
) -> tuple[CodeResult, str]:
    na, nb = normalise(row.normaliser, x), normalise(row.normaliser, y)
    if row.normaliser == "none":
        return "needs_interpretation", "textual_value"
    if not na.ok or not nb.ok:
        return "needs_interpretation", na.reason or nb.reason
    if row.normaliser == "enum":
        if {str(na.value), str(nb.value)} & set(row.unknown_values):
            return "needs_interpretation", "unknown_value"
        return ("equal", "") if na.value == nb.value else ("mismatch", "enum_differs")
    if row.normaliser == "id":
        a_id, b_id = str(na.value), str(nb.value)
        if redirects is not None:
            a_id, b_id = redirects.get(a_id, a_id), redirects.get(b_id, b_id)
        if a_id == b_id:
            return "equal", ""
        if row.follow_redirects and redirects is None:
            return "needs_interpretation", "company_redirect_unresolved"
        return "mismatch", "id_differs"
    if row.normaliser == "iso_date":
        return ("equal", "") if na.value == nb.value else ("mismatch", "date_differs")
    if row.normaliser == "name":
        strong, possible = name_bands
        score = name_match(str(na.value), str(nb.value)).score
        if score >= strong:
            return "equal", ""
        if score >= possible:
            return "needs_interpretation", f"name_score:{score}"
        return "mismatch", f"name_score:{score}"
    if row.normaliser == "compat":
        compat = row.compat or {}
        allowed = compat.get(str(na.value))
        if allowed is None or not any(str(nb.value) in v for v in compat.values()):
            return "needs_interpretation", "compat_unknown"
        return ("equal", "") if str(nb.value) in allowed else ("mismatch", "compat_differs")
    # days: numbers within the tolerance after unit conversion of b into a's unit
    va, vb = Decimal(na.value), Decimal(nb.value)
    if unit_a and unit_b and unit_a != unit_b:
        conv = convert(vb, unit_b, unit_a)
        if isinstance(conv, Incompatible):
            return "needs_interpretation", "unit_incompatible"
        vb = conv.value
    limit = Decimal(0)
    if tol is not None:
        abs_part = tol.abs if tol.abs is not None else Decimal(0)
        if tol.abs is not None and tol.unit and unit_a and tol.unit != unit_a:
            conv_t = convert(tol.abs, tol.unit, unit_a)
            if isinstance(conv_t, Incompatible):
                return "needs_interpretation", "tolerance_unit_incompatible"
            abs_part = conv_t.value
        rel_part = (tol.rel or Decimal(0)) * max(abs(va), abs(vb))
        limit = max(abs_part, rel_part)
    return ("equal", "") if abs(va - vb) <= limit else ("mismatch", "outside_tolerance")


def compare_values(
    row: ConsistencyRow,
    a: Extracted,
    b: Extracted,
    tol: Tolerance | None,
    *,
    name_bands: tuple[Decimal, Decimal],
    redirects: Mapping[str, str] | None = None,
) -> tuple[CodeResult, list[str], str]:
    basis = _basis_differs(a, b)
    if basis:
        return "needs_interpretation", basis, "basis_differs"
    results = [
        _one(
            row,
            x,
            y,
            unit_a=a.unit,
            unit_b=b.unit,
            tol=tol,
            name_bands=name_bands,
            redirects=redirects,
        )
        for x in a.values
        for y in b.values
    ]
    codes = {r for r, _ in results}
    reason = next((why for r, why in results if r != "equal"), "")
    if codes == {"equal"}:
        result: CodeResult = "equal"
    elif codes == {"equal", "mismatch"} or codes == {"mismatch"}:
        result = "mismatch"
    else:
        result = "needs_interpretation"
    if result == "mismatch" and row.mode == "interpret_only":
        return "needs_interpretation", [], f"interpret_only:{reason}"
    return result, [], reason


def compare_pair(
    row: ConsistencyRow,
    a: Extracted,
    b: Extracted,
    tol: Tolerance | None,
    *,
    name_bands: tuple[Decimal, Decimal],
    redirects: Mapping[str, str] | None = None,
) -> PairResult:
    result, basis, reason = compare_values(
        row, a, b, tol, name_bands=name_bands, redirects=redirects
    )
    return PairResult(
        code_result=result,
        basis_differs=basis,
        tolerance_used=None if tol is None else tol.model_dump(mode="json", exclude_none=True),
        compared=(a, b),
        reason=reason,
    )
