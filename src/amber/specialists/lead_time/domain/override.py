"""Anchor the forecast to a current quote."""

from decimal import Decimal

from amber.core.contract.tasks.lead_time import IntervalMethod, Quantiles
from amber.specialists.lead_time.domain.units import round_days


def quote_override(
    quote_days: int,
    class_q: Quantiles | None,
    slip: Decimal,
) -> tuple[Quantiles, IntervalMethod]:
    if class_q is None:
        upper = round_days(Decimal(quote_days) * (1 + slip), kind="p80")
        return Quantiles(p10=quote_days, p50=quote_days, p80=upper), "quote_only_slip"
    p90 = class_q.p90
    return (
        Quantiles(
            p10=min(quote_days, class_q.p10),
            p50=quote_days,
            p80=quote_days + max(0, class_q.p80 - class_q.p50),
            p90=quote_days + max(0, p90 - class_q.p50) if p90 is not None else None,
        ),
        "quote_override_class_spread",
    )
