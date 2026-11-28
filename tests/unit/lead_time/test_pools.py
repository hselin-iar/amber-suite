from decimal import Decimal

import pytest

from amber.core.contract.tasks.lead_time import Quantiles
from amber.specialists.lead_time.domain.baseline import b0c
from amber.specialists.lead_time.domain.components import (
    PiecewiseUniformComponent,
    UniformComponent,
)
from amber.specialists.lead_time.domain.override import quote_override
from amber.specialists.lead_time.domain.pools import NoComponents, linear_pool, quantile_average
from amber.specialists.lead_time.models import NormalizedRange


def test_piecewise_expert_mass() -> None:
    component = PiecewiseUniformComponent(10, 20, 30, 0.5, 1)
    assert component.support == (5, 35)
    assert [component.cdf(x) for x in (10, 20, 30)] == pytest.approx([0.1, 0.5, 0.9])
    assert [component.quantile(p) for p in (0.1, 0.5, 0.9)] == pytest.approx([10, 20, 30])


def test_linear_pool_preserves_point_masses() -> None:
    components = [UniformComponent(0, 0, 1), UniformComponent(10, 10, 1)]
    assert list(linear_pool(components).values()) == pytest.approx([0, 0, 10, 10], abs=0.01)
    assert list(quantile_average(components).values()) == [5, 5, 5, 5]
    with pytest.raises(NoComponents):
        linear_pool([UniformComponent(0, 10, 0)])


def test_quote_override_and_baseline() -> None:
    result, method = quote_override(
        456, Quantiles(p10=420, p50=450, p80=513, p90=550), Decimal("0.15")
    )
    assert method == "quote_override_class_spread"
    assert (result.p10, result.p50, result.p80) == (420, 456, 519)
    assert (
        b0c(
            [
                NormalizedRange("row-a", 100, 120, (), frozenset(), None),
                NormalizedRange("row-b", 120, 140, (), frozenset(), None),
            ]
        )
        == 120
    )
