from pathlib import Path

import pytest
from pydantic import ValidationError

from amber.core.contract.tasks.vendor_discovery import TASK_MODELS

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures/vendor_discovery"


@pytest.mark.parametrize("tool", ["find_vendors", "resolve_entity", "recheck_entities"])
def test_golden_task_round_trip_and_strictness(tool: str) -> None:
    model = TASK_MODELS[f"vendor_discovery.{tool}"]
    task = model.model_validate_json((FIXTURES / f"{tool}.task.json").read_bytes())
    assert model.model_validate_json(task.model_dump_json()) == task
    with pytest.raises(ValidationError, match="Extra inputs"):
        model.model_validate({**task.model_dump(), "unexpected": True})
