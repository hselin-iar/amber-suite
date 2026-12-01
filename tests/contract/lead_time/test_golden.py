from pathlib import Path

import pytest
from pydantic import BaseModel

from amber.core.contract import Envelope, Request
from amber.core.contract.ids import subject_key
from amber.core.contract.tasks.lead_time import (
    SUBJECT_FAMILY,
    CheckQuoteTask,
    EstimateLeadTimeTask,
    EvidenceRowSetPayload,
    LeadTimeEstimatePayload,
    LeadTimeFindingType,
    MilestonePair,
    QuoteCheckPayload,
    RefreshEvidenceTask,
    subject_ids_for,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "lead_time"


@pytest.mark.parametrize(
    ("tool", "task_model", "finding_type", "payload_model"),
    [
        ("estimate_lead_time", EstimateLeadTimeTask, "lead_time_estimate", LeadTimeEstimatePayload),
        ("check_quote", CheckQuoteTask, "quote_check", QuoteCheckPayload),
        ("refresh_evidence", RefreshEvidenceTask, "evidence_row_set", EvidenceRowSetPayload),
    ],
)
def test_golden_tool_round_trip(
    tool: str,
    task_model: type[BaseModel],
    finding_type: LeadTimeFindingType,
    payload_model: type[BaseModel],
) -> None:
    request = Request.model_validate_json((FIXTURES / f"{tool}.request.json").read_bytes())
    envelope = Envelope.model_validate_json((FIXTURES / f"{tool}.envelope.json").read_bytes())
    task = task_model.model_validate(request.task)
    assert task_model.model_validate_json(task.model_dump_json()) == task
    assert Envelope.model_validate_json(envelope.model_dump_json()) == envelope
    assert envelope.request_id == request.request_id
    assert envelope.correlation_id == request.correlation_id
    (finding,) = envelope.findings
    assert finding.type == f"lead_time.{finding_type}"
    payload = payload_model.model_validate(finding.payload)
    assert payload_model.model_validate_json(payload.model_dump_json()) == payload
    raw_pair = finding.payload.get("milestone_pair")
    pair = MilestonePair.model_validate(raw_pair) if raw_pair is not None else None
    ids = subject_ids_for(finding_type, finding.payload, pair)
    assert finding.subject_key == subject_key(SUBJECT_FAMILY[finding_type], {"ids": ids})
    if isinstance(payload, LeadTimeEstimatePayload):
        assert (payload.p10_days, payload.p50_days, payload.p80_days) == (420, 456, 519)
        assert payload.to_values() == finding.values
        values = {value.field: value.value for value in finding.values}
        assert values["lead_time_p50_weeks"] == 65.1
        assert values["lead_time_p80_weeks"] == 74.1
