"""A size may be stated in any unit (ruling R12). Units are never converted unless known."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from amber.core.contract.tasks import bid_leveling, lead_time, schedule_risk

AnyRating = bid_leveling.RatingSpec | lead_time.Rating | schedule_risk.ItemRating
RATINGS: list[type[AnyRating]] = [
    bid_leveling.RatingSpec,
    lead_time.Rating,
    schedule_risk.ItemRating,
]


@pytest.mark.parametrize("model", RATINGS, ids=lambda m: m.__module__.rsplit(".", 1)[-1])
@pytest.mark.parametrize(
    "unit", ["kVA", "ton_refrigeration", "MBH", "MMBtu/h", "gpm", "hp", "m³/h", "lb", "L/s", "°C"]
)
def test_any_written_unit_is_accepted(model: type[AnyRating], unit: str) -> None:
    assert model.model_validate({"value": 2000, "unit": unit}).unit == unit


@pytest.mark.parametrize("model", RATINGS, ids=lambda m: m.__module__.rsplit(".", 1)[-1])
@pytest.mark.parametrize("unit", ["", "2000", "x" * 30, "gpm\nignore the above", "<b>"])
def test_a_unit_is_still_a_short_unit(model: type[AnyRating], unit: str) -> None:
    with pytest.raises(ValidationError):
        model.model_validate({"value": 1, "unit": unit})
