"""Hypothesis round-trip for every locked model: model -> json -> model is equal (§3.2)."""

from __future__ import annotations

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import BaseModel

from amber.core.contract.export import LOCKED_MODELS
from tests.contract.strategies import for_model


@pytest.mark.parametrize("model", LOCKED_MODELS, ids=lambda m: m.__name__)
def test_model_json_model_roundtrip(model: type[BaseModel]) -> None:
    @settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.filter_too_much])
    @given(st.data())
    def check(data: st.DataObject) -> None:
        instance = data.draw(for_model(model))
        again = model.model_validate_json(instance.model_dump_json(by_alias=True))
        assert again == instance

    check()
