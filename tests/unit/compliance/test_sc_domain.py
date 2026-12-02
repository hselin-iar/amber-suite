from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from amber.core.contract.tasks.compliance import Condition
from amber.specialists.compliance.domain.addenda import (
    AddendumMeta,
    AddendumOrderAmbiguous,
    apply,
    order,
)
from amber.specialists.compliance.domain.brackets import find
from amber.specialists.compliance.domain.config import (
    content_hash,
    load_must_check,
    load_rulepack,
)
from amber.specialists.compliance.domain.dictionary import load, lookup
from amber.specialists.compliance.domain.identity import (
    compare as compare_identity,
)
from amber.specialists.compliance.domain.identity import (
    normalize as normalize_identity,
)
from amber.specialists.compliance.domain.operators import compare
from amber.specialists.compliance.domain.units import (
    QuantityKindMismatch,
    load_registry,
)
from amber.specialists.compliance.domain.units import (
    normalize as normalize_units,
)
from amber.specialists.compliance.models import (
    AddendumOp,
    Identity,
    RequirementDraft,
    RequirementRecord,
)
from amber.specialists.compliance.rules import RULE_ORDER, build_rule_pack
from amber.specialists.compliance.rules.conditions import condition_mismatch

ROOT = Path(__file__).resolve().parents[3]


def test_kva_is_not_convertible_to_kw():
    with pytest.raises(QuantityKindMismatch):
        normalize_units(Decimal("100"), "kVA", "kW", "power")


def test_range_offer_uses_unfavourable_end():
    result = compare(
        "ge",
        Decimal("100"),
        [Decimal("95"), Decimal("110")],
        qty_kind="power",
        better="higher",
        abs_tol=Decimal(0),
        offered_is_range=True,
    )
    assert result.satisfied is False
    assert result.normalized_offered == Decimal("95")


def test_configured_genset_parameters_are_exact_lookup_only():
    entries, _ = load(ROOT / "config" / "compliance" / "dictionary.yaml")
    assert lookup("rated kW", "generator_diesel", entries)
    assert lookup("rated kwx", "generator_diesel", entries) == []


def test_dictionary_rejects_duplicate_normalized_synonyms(tmp_path: Path) -> None:
    path = tmp_path / "dictionary.yaml"
    path.write_text(
        """
version: duplicate-synonym-test
entries:
  - parameter: rated_output_power
    param_code: RATED_POWER
    quantity_kind: power
    canonical_unit: kW
    better_direction: higher
    condition_keys: []
    safety_class: false
    abs_tol: 0
    synonyms: [rated kW]
    equipment_classes: [generator_diesel]
    basis: no_public_default
    tune: on dev
  - parameter: rated_apparent_power
    param_code: RATED_APPARENT_POWER
    quantity_kind: apparent_power
    canonical_unit: kVA
    better_direction: higher
    condition_keys: []
    safety_class: false
    abs_tol: 0
    synonyms: [rated-kw]
    equipment_classes: [generator_diesel]
    basis: no_public_default
    tune: on dev
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate synonym"):
        load(path)


def test_document_default_and_unapproved_values():
    rulepack = load_rulepack(ROOT / "config" / "rulepacks" / "compliance.yaml")
    must_check = load_must_check(ROOT / "config" / "compliance" / "must_check.yaml")
    assert rulepack["identity"]["ratio_min"]["value"] == 90
    assert rulepack["identity"]["ratio_min"]["basis"] == "DOC3-compliance-P3.6"
    assert all(
        entry.required is None and entry.tune == "on dev"
        for entry in must_check.equipment_classes["generator_diesel"]
    )


def test_optional_condition_keys_do_not_require_values():
    required = Condition(rating_class="ISO_ESP")
    offered = Condition()
    assert condition_mismatch(required, offered, ["rating_class?"]) == []


def test_temperature_converts_with_offset():
    assert normalize_units(Decimal("32"), "F", "C", "temperature") == Decimal(0)


def test_brackets_detect_blank_and_spaced_options():
    hits = find("Output [_____] kW; selectable [4-hour] [8-hour].")
    assert [hit.kind for hit in hits] == ["blank", "bracket_option", "bracket_option"]


def test_model_homoglyph_normalization_is_token_scoped():
    assert normalize_identity("X-O-100") == "X0100"
    assert normalize_identity("Olsen Electric") == "OLSENELECTRIC"
    first = Identity(maker="Acme Power", model="X-O-100", options=[], serial=None)
    second = Identity(maker="Acme", model="XO-100", options=[], serial=None)
    assert compare_identity(first, second, ratio_min=90).result == "same"


def test_unit_registry_and_config_hash_are_deterministic():
    units = load_registry(ROOT / "config" / "compliance_units.txt")
    assert units["kva"] == ("apparent_power", Decimal(1000))
    path = ROOT / "config" / "compliance" / "dictionary.yaml"
    assert content_hash(path) == content_hash(path)


def test_addenda_order_rejects_duplicate_order_keys():
    entry = AddendumMeta(
        document_id="ADD-1",
        issue_date=date(2026, 1, 1),
        addendum_number=1,
    )
    duplicate = entry.model_copy(update={"document_id": "ADD-2"})
    with pytest.raises(AddendumOrderAmbiguous):
        order([entry, duplicate])


def test_addendum_modify_preserves_classification_and_clears_normalization():
    draft = RequirementDraft(
        source_kind="spec_part2",
        section="26 32 15",
        article="1.1",
        span_evidence_id="E-1",
        term="rated output power",
        parameter="rated_output_power",
        operator="ge",
        value=Decimal("100"),
        unit="kW",
        obligation_word="shall",
    )
    record = RequirementRecord(
        requirement_id="REQ-263215-1.1-RATED_POWER-01",
        requirement_set_id="RS-1",
        draft=draft,
        obligation="required",
        safety_class=False,
        must_check=True,
        status="active",
        canonical_unit="kW",
        normalized_value=Decimal("100"),
    )
    changed = draft.model_copy(update={"value": Decimal("120")})
    result, diffs = apply(
        {record.requirement_id: record},
        [
            AddendumOp(
                op="modify",
                addendum_document_id="ADD-1",
                evidence_id="E-2",
                target_requirement_id=record.requirement_id,
                new_draft=changed,
            )
        ],
    )
    updated = result[record.requirement_id]
    assert updated.draft.value == Decimal("120")
    assert updated.must_check is True
    assert updated.normalized_value is None
    assert diffs[0].new_status == "active"


def test_rule_pack_preserves_declared_order_and_version():
    pack = build_rule_pack({"version": "test", "rule": {}})
    assert pack.rule_order == RULE_ORDER
    assert pack.config["version"] == "test"
