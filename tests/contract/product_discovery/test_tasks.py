from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from amber.core.contract.tasks.product_discovery import (
    PAYLOAD_MODELS,
    SUBJECT_FAMILY,
    TASK_MODELS,
    PdFindingType,
)


@pytest.mark.parametrize("tool", ["find_alternatives", "compare_candidates", "resolve_product"])
def test_task_round_trip(tool: str) -> None:
    model = TASK_MODELS[f"product_discovery.{tool}"]
    root = Path(__file__).resolve().parents[3] / "fixtures/product_discovery"
    task = model.model_validate_json((root / f"{tool}.task.json").read_bytes())
    assert model.model_validate_json(task.model_dump_json()) == task
    with pytest.raises(ValidationError, match="Extra inputs"):
        model.model_validate({**task.model_dump(), "price": 1})


def test_payload_and_subject_registries_cover_the_wire_types() -> None:
    assert set(PAYLOAD_MODELS) == set(SUBJECT_FAMILY) == set(get_args(PdFindingType))
