import base64
import hashlib
import json
from decimal import Decimal
from typing import Literal

from amber.core.contract.tasks.compliance import Operator, RequiredValue
from amber.specialists.compliance.models import Comparison


def worst_end(offered: list[Decimal], better: str) -> Decimal:
    if len(offered) != 2:
        raise ValueError("an offered range must contain exactly two values")
    if better == "higher":
        return min(offered)
    if better == "lower":
        return max(offered)
    raise ValueError(f"range comparison requires higher/lower direction, got {better!r}")


def compare(
    op: Operator,
    required: RequiredValue,
    offered: RequiredValue,
    *,
    qty_kind: str,
    better: Literal["higher", "lower", "none"],
    abs_tol: Decimal,
    offered_is_range: bool,
) -> Comparison:
    if abs_tol < 0:
        raise ValueError("abs_tol cannot be negative")
    if op == "in_set":
        if not isinstance(required, list):
            raise TypeError("in_set requires a list of required values")
        if isinstance(offered, list):
            satisfied = set(offered).issubset(set(required))
        else:
            satisfied = offered in required
        return _comparison(satisfied, required, offered, None, "set membership")
    if op in ("text_judgment", "listed_to", "has_feature"):
        if op == "has_feature" and isinstance(required, str):
            offered_text = (
                " ".join(str(item) for item in offered) if isinstance(offered, list) else offered
            )
            if not isinstance(offered_text, str):
                return _comparison(None, required, offered, None, f"{qty_kind}: requires judgment")
            satisfied = required.casefold() in offered_text.casefold()
            return _comparison(satisfied, required, offered, None, f"{qty_kind}: feature")
        return _comparison(None, required, offered, None, f"{qty_kind}: requires judgment")
    if required is None or offered is None:
        return _comparison(None, required, offered, None, "missing comparison value")
    if offered_is_range and isinstance(offered, list):
        if not all(isinstance(value, Decimal) for value in offered):
            raise TypeError("offered range must contain Decimal values")
        offered_dec_range = [value for value in offered if isinstance(value, Decimal)]
        offered_value: Decimal | str = worst_end(offered_dec_range, better)
    elif isinstance(offered, list):
        resolved = _range_or_set_value(offered, op, required, abs_tol)
        if not isinstance(resolved, (Decimal, str)):
            return _comparison(
                resolved if isinstance(resolved, bool) else None,
                required,
                offered,
                None,
                f"{qty_kind}: set",
            )
        offered_value = resolved
    else:
        offered_value = offered

    if op == "range":
        if not isinstance(required, list) or len(required) != 2:
            raise TypeError("range requires two required bounds")
        if not isinstance(offered_value, Decimal):
            return _comparison(None, required, offered_value, None, "range needs numeric values")
        lo, hi = required
        if not isinstance(lo, Decimal) or not isinstance(hi, Decimal):
            raise TypeError("range bounds must be Decimal values")
        satisfied = lo <= offered_value <= hi
        margin = min(offered_value - lo, hi - offered_value)
        return _comparison(satisfied, required, offered_value, margin, "within required range")
    if not isinstance(required, Decimal) or not isinstance(offered_value, Decimal):
        if op == "eq":
            return _comparison(required == offered_value, required, offered_value, None, "equality")
        return _comparison(None, required, offered_value, None, "non-numeric value")

    operations = {
        "ge": lambda: offered_value >= required,
        "gt": lambda: offered_value > required,
        "le": lambda: offered_value <= required,
        "lt": lambda: offered_value < required,
        "eq": lambda: abs(offered_value - required) <= abs_tol,
        "nominal_tol": lambda: abs(offered_value - required) <= abs_tol,
        "dimension_max": lambda: offered_value <= required,
    }
    if op not in operations:
        raise ValueError(f"unsupported operator: {op}")
    delta = offered_value - required
    margin = (
        abs_tol - abs(delta)
        if op in ("eq", "nominal_tol")
        else (delta if op in ("ge", "gt") else -delta)
    )
    return _comparison(operations[op](), required, offered_value, margin, f"{qty_kind}: {op}")


def _range_or_set_value(
    offered: list[Decimal] | list[str],
    op: Operator,
    required: RequiredValue,
    abs_tol: Decimal,
) -> object:
    del op, abs_tol
    decimals = [value for value in offered if isinstance(value, Decimal)]
    if len(offered) != 2 or len(decimals) != 2:
        raise TypeError("offered list must be a two-value numeric range")
    if not isinstance(required, Decimal):
        return None
    lo, hi = decimals
    if lo <= required <= hi:
        return required
    return lo if abs(lo - required) <= abs(hi - required) else hi


def _comparison(
    satisfied: bool | None,
    required: object,
    offered: object,
    margin: Decimal | None,
    reason: str,
) -> Comparison:
    return Comparison(
        computation_id=_computation_id([reason, required, offered, margin, satisfied]),
        satisfied=satisfied,
        margin=margin,
        normalized_required=required if isinstance(required, Decimal) else None,
        normalized_offered=offered if isinstance(offered, Decimal) else None,
        reason=reason,
    )


def _computation_id(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    digest = base64.b32encode(hashlib.sha256(encoded).digest()).decode().lower()[:26]
    return f"cmp-{digest}"
