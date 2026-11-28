"""§3.2 edge cases: unknown input enum rejected; unknown output enum -> "other" + warning."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from amber.core.contract import Envelope, Evidence, HumanDecision, Request
from amber.core.contract.envelope import UNKNOWN_ENUM_CHECK_ID


def _evidence(tier: str) -> dict[str, Any]:
    return {
        "evidence_id": "E-1",
        "tier": tier,
        "side": "requirement",
        "document_id": "D-1",
        "document_version_hash": "h",
        "locator": {"page": 1, "bbox": None},
        "content_hash": "c",
        "quote": "q",
        "verified": True,
    }


def _envelope(tier: str) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "request_id": "q",
        "correlation_id": "c",
        "result_id": "R-1",
        "specialist": {"id": "bid_leveling", "version": "0.1.0"},
        "model_runtime": None,
        "status": "complete",
        "summary": "s",
        "findings": [],
        "evidence": [_evidence(tier)],
        "open_items": [],
        "handoff_requests": [],
        "assumptions": [],
        "checks_run": [],
        "depends_on": [],
        "as_of": None,
        "valid_until": None,
        "created_at": "2026-11-28T12:00:00Z",
        "review": {"status": "NOT_REQUIRED", "reviewer_role": None},
        "errors": [],
        "run": {
            "run_id": "r",
            "prompt_version": "p",
            "rule_pack_version": "v",
            "egress_log_ref": None,
            "mode": "pipeline",
            "budget_used": {},
            "duration_ms": 1,
            "cost_estimate": None,
            "profile_hash": "sha256:x",
            "weights_sha256": None,
            "capability_downgrade": False,
            "reviewer_same_family": False,
        },
    }


def test_unknown_output_enum_maps_to_other_with_checks_run_warning() -> None:
    envelope = Envelope.model_validate(_envelope("satellite_image"))
    assert envelope.evidence[0].tier == "other"
    (warning,) = envelope.checks_run
    assert warning.check_id == UNKNOWN_ENUM_CHECK_ID
    assert warning.location == "EvidenceTier"
    assert "'satellite_image'" in warning.message


def test_known_output_enum_adds_no_warning_and_roundtrip_is_stable() -> None:
    envelope = Envelope.model_validate(_envelope("document_text"))
    assert envelope.checks_run == []
    other = Envelope.model_validate(_envelope("satellite_image"))
    assert Envelope.model_validate_json(other.model_dump_json()) == other


def test_unknown_output_enum_outside_an_envelope_still_maps_to_other() -> None:
    assert Evidence.model_validate(_evidence("satellite_image")).tier == "other"


def test_unknown_input_enum_is_rejected() -> None:
    with pytest.raises(ValidationError):
        HumanDecision(
            decision_id="d",
            kind="award_winner",  # pyright: ignore[reportArgumentType]
            subject_ref="s",
            subject_hash="h",
            decided_by="human:1",
            decided_at=datetime(2026, 11, 28, tzinfo=UTC),
            decision={},
            reasons=[],
        )
    with pytest.raises(ValidationError):
        Request.model_validate(
            {
                "schema_version": "1.0.0",
                "request_id": "q",
                "correlation_id": "c",
                "caller": "amber",
                "project_id": "p",
                "package_id": None,
                "jurisdiction_profile_id": "j",
                "deployment_profile_id": "d",
                "mode": "BATCH",
                "task": {},
            }
        )
