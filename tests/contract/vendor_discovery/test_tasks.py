from pathlib import Path

import pytest
from pydantic import ValidationError

from amber.core.contract import Envelope, Request
from amber.core.contract.tasks.vendor_discovery import TASK_MODELS

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures/vendor_discovery"


@pytest.mark.parametrize("tool", ["find_vendors", "resolve_entity", "recheck_entities"])
def test_golden_task_round_trip_and_strictness(tool: str) -> None:
    model = TASK_MODELS[f"vendor_discovery.{tool}"]
    request = Request.model_validate_json((FIXTURES / f"{tool}.request.json").read_bytes())
    envelope = Envelope.model_validate_json((FIXTURES / f"{tool}.envelope.json").read_bytes())
    task = model.model_validate(request.task)
    assert Envelope.model_validate_json(envelope.model_dump_json()) == envelope
    assert envelope.request_id == request.request_id
    assert envelope.correlation_id == request.correlation_id
    assert model.model_validate_json(task.model_dump_json()) == task
    with pytest.raises(ValidationError, match="Extra inputs"):
        model.model_validate({**task.model_dump(), "unexpected": True})
