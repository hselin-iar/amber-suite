from datetime import date
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from amber.core.contract.tasks.prequal import (
    PAYLOAD_MODELS,
    BuildCriteriaSetTask,
    CheckExpiryTask,
    PrequalFindingType,
    TradeScope,
)


def test_independent_tasks_round_trip() -> None:
    build = BuildCriteriaSetTask(
        policy_document_ids=["DOC-SYN-POLICY"],
        trade_scope=TradeScope(work_states=["VA"], csi_sections=["26 32 13"]),
        policy_profile_id="prequal_default_us",
    )
    assert BuildCriteriaSetTask.model_validate_json(build.model_dump_json()) == build
    expiry = CheckExpiryTask(result_ids=["SYN-RESULT"], as_of_date=date(2026, 11, 29))
    assert CheckExpiryTask.model_validate_json(expiry.model_dump_json()) == expiry
    with pytest.raises(ValidationError, match="Extra inputs"):
        BuildCriteriaSetTask.model_validate({**build.model_dump(), "price_view": True})


def test_payload_registry_is_complete() -> None:
    assert set(PAYLOAD_MODELS) == set(get_args(PrequalFindingType))


def test_assess_vendors_strict_identity_and_unique_company() -> None:
    from amber.core.contract.tasks.prequal import AssessVendorsTask
    from amber.core.contract.tasks.vendor_discovery import IdentityStatus

    data = {
        "criteria_set_id": "synthetic",
        "criteria_set_hash": "sha256:synthetic",
        "vendors": [{"company_id": "synthetic-company", "identity_status": "UNVERIFIED"}],
    }
    task = AssessVendorsTask.model_validate(data)
    assert task.vendors[0].identity_status is IdentityStatus.UNVERIFIED
    assert AssessVendorsTask.model_validate_json(task.model_dump_json()) == task

    for vendors in (data["vendors"] * 2, [{"company_id": "synthetic", "role": "extra"}]):
        with pytest.raises(ValidationError):
            AssessVendorsTask.model_validate({**data, "vendors": vendors})


def test_golden_tasks() -> None:
    from amber.core.contract.tasks.prequal import AssessVendorsTask

    root = Path(__file__).resolve().parents[3] / "fixtures/prequal"
    for name, model in (
        ("assess_vendors", AssessVendorsTask),
        ("build_criteria_set", BuildCriteriaSetTask),
        ("check_expiry", CheckExpiryTask),
    ):
        task = model.model_validate_json((root / f"{name}.task.json").read_text(encoding="utf-8"))
        assert model.model_validate_json(task.model_dump_json()) == task
