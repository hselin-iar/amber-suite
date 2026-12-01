from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from amber.core.contract import Locator
from amber.specialists.product_discovery.config import Setting, load_config
from amber.specialists.product_discovery.domain.cells import Requirement
from amber.specialists.product_discovery.domain.clause import (
    ClauseInput,
    keyword_outcome,
    reconcile,
    scan_clause_candidates,
)
from amber.specialists.product_discovery.domain.modal import class_from_modal
from amber.specialists.product_discovery.domain.normalize import find_model_span
from amber.specialists.product_discovery.domain.requirements_view import Unmapped, from_compliance
from amber.specialists.product_discovery.domain.unit_table import convert
from amber.specialists.product_discovery.rules import clause_effects, restrict_listing

ROOT = Path(__file__).resolve().parents[3]


def test_config_ucum_and_required_basis() -> None:
    config = load_config(ROOT / "config")
    assert len(config.units) == 48
    assert len(config.profiles) == 6
    assert config.rules.settings["near_miss_pct"].value is None
    assert convert(Decimal(2), "MW", "kW") == 2000
    with pytest.raises(ValidationError, match="basis"):
        Setting.model_validate({"value": 1})


@pytest.mark.parametrize(
    ("operator", "expected"), [("ge", ">="), ("gt", ">"), ("le", "<="), ("lt", "<")]
)
def test_compliance_operator_and_unit(operator: str, expected: str) -> None:
    config = load_config(ROOT / "config")
    mapped = from_compliance(
        {
            "requirement_id": "SYN-COMP-REQ",
            "status": "active",
            "operator": operator,
            "value": "12",
            "unit": "kVA",
            "obligation": "required",
            "must_check": True,
            "condition": {"power_factor": "0.8"},
        },
        config.units,
    )
    assert isinstance(mapped, Requirement)
    assert (mapped.operator, mapped.unit, mapped.condition.pf) == (expected, "kV.A", Decimal(".8"))
    assert mapped.must_match


def test_unmapped_and_inactive_compliance_requirements() -> None:
    units = load_config(ROOT / "config").units
    base = {"status": "active", "requirement_id": "SYN-COMP-REQ"}
    assert from_compliance({**base, "operator": "text_judgment"}, units) == Unmapped(
        "SYN-COMP-REQ", "judgment_text"
    )
    assert from_compliance({**base, "status": "deleted_by_addendum"}, units) is None


def test_clause_scan_and_modal_conflict() -> None:
    assert (
        keyword_outcome("Submit a substitution request, but no substitutions are permitted.")
        == "NOT_PERMITTED"
    )
    source = ClauseInput(
        "SYN-DOC", Locator(page=2, bbox=None, char_span=(100, 128)), "Sole source for this fixture"
    )
    (match,) = scan_clause_candidates([source])
    assert match.page == 2
    assert match.keyword_outcome == "SOLE_SOURCE"
    assert reconcile("SILENT", match.keyword_outcome).disagree
    effects = clause_effects("SILENT", match.keyword_outcome)
    assert restrict_listing("SHORTLIST_FOR_REVIEW", effects) == "INSUFFICIENT_EVIDENCE"
    assert restrict_listing("INSUFFICIENT_EVIDENCE", ()) == "INSUFFICIENT_EVIDENCE"
    assert class_from_modal("Shall include the required feature; another is preferred.").conflict


def test_model_span_rejects_suffix_and_homoglyph() -> None:
    assert find_model_span("See ND-2000S for the rating", "ND2000S") is not None
    assert find_model_span("See ND-2000SE for the rating", "ND2000S") is None
    assert find_model_span("See ND-2000\u0405 for the rating", "ND2000S") is None
