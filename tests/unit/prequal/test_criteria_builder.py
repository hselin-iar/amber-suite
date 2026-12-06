"""Unit tests for prequal criteria builder, overrides (E33), and PQ-19 restrictions."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from amber.core.contract.registries import OpenItemReason
from amber.core.contract.tasks.prequal import BuildCriteriaSetTask, CriterionTemplate, TradeScope
from amber.specialists.prequal.config import load_config
from amber.specialists.prequal.criteria_builder import PolicyLineMappingClaim, build_criteria_set

CONFIG_ROOT = Path("config")


def test_criteria_builder_override_keeps_hard_flags_and_missing_pkg_value() -> None:
    cfg = load_config(CONFIG_ROOT, "prequal_default_us")
    task = BuildCriteriaSetTask(
        policy_document_ids=["DOC-POL-1"],
        package_value_usd=None,
        trade_scope=TradeScope(work_states=["VA"]),
        policy_profile_id="prequal_default_us",
        override_thresholds={
            "insurance.gl_each_occurrence_usd": Decimal(2_000_000),
            "bonding.single_multiple": Decimal(1_500_000),
        },
    )
    claims = [
        PolicyLineMappingClaim(
            template=CriterionTemplate.insurance_limit,
            parameter="insurance.gl_each_occurrence_usd",
            operator=">=",
            threshold_text="USD 1,000,000",
            evidence_ids=["EV-POL-1"],
            document_id="DOC-POL-1",
            page=1,
        )
    ]
    res = build_criteria_set(
        claims,
        cfg,
        task,
        criteria_set_id="CS-SYN-v1",
        version=1,
        package_id="PKG-SYN",
        jurisdiction_profile_id="us_va",
        result_id="R-SYN",
        policy_doc_hashes={"DOC-POL-1": "sha256:" + "a" * 64},
        built_at=datetime(2026, 12, 4, tzinfo=UTC),
    )
    assert res.should_freeze
    assert res.criteria_set.hash == res.computed_hash
    by_tmpl = {c.template: c for c in res.criteria_set.criteria}
    gl = by_tmpl[CriterionTemplate.insurance_limit]
    assert gl.threshold == Decimal(2_000_000)
    assert gl.source == "human_override"
    assert not gl.hard
    bonding = by_tmpl[CriterionTemplate.bonding_single]
    assert not bonding.required
    assert any(oi.reason_code == OpenItemReason.EVIDENCE_INSUFFICIENT for oi in res.open_items)


def test_criteria_builder_unmapped_and_conflict_remain_unfrozen() -> None:
    cfg = load_config(CONFIG_ROOT, "prequal_default_us")
    task = BuildCriteriaSetTask(
        policy_document_ids=["DOC-POL-1"],
        package_value_usd=Decimal(5_000_000),
        trade_scope=TradeScope(work_states=["VA"]),
        policy_profile_id="prequal_default_us",
    )
    claims = [
        PolicyLineMappingClaim(
            template=None,
            threshold_text="TBD",
            evidence_ids=["EV-1"],
            document_id="DOC-POL-1",
            page=1,
        ),
        PolicyLineMappingClaim(
            template=CriterionTemplate.insurance_limit,
            parameter="insurance.gl_each_occurrence_usd",
            threshold_text="USD 1,000,000",
            evidence_ids=["EV-2"],
            document_id="DOC-POL-1",
            page=2,
        ),
        PolicyLineMappingClaim(
            template=CriterionTemplate.insurance_limit,
            parameter="insurance.gl_each_occurrence_usd",
            threshold_text="USD 2,000,000",
            evidence_ids=["EV-3"],
            document_id="DOC-POL-1",
            page=3,
        ),
    ]
    res = build_criteria_set(
        claims,
        cfg,
        task,
        criteria_set_id="CS-SYN-v1",
        version=1,
        package_id="PKG-SYN",
        jurisdiction_profile_id="us_va",
        result_id="R-SYN",
        policy_doc_hashes={"DOC-POL-1": "sha256:" + "a" * 64},
    )
    assert not res.should_freeze
    assert res.has_unmapped
    assert res.criteria_set.frozen_at is None
    assert len([f for f in res.findings if f.type == "policy_line_unmapped"]) == 2
    assert all(oi.blocking for oi in res.open_items)


def test_criteria_builder_pq19_restricted_template_marks_info_only() -> None:
    cfg = load_config(CONFIG_ROOT, "prequal_default_us")
    task = BuildCriteriaSetTask(
        policy_document_ids=["DOC-POL-1"],
        package_value_usd=Decimal(5_000_000),
        trade_scope=TradeScope(work_states=["CA"]),
        policy_profile_id="prequal_default_us",
        override_thresholds={"emr.band_met_max": Decimal("0.90")},
    )
    res = build_criteria_set(
        [],
        cfg,
        task,
        criteria_set_id="CS-SYN-CA-v1",
        version=1,
        package_id="PKG-SYN-CA",
        jurisdiction_profile_id="us_ca",
        result_id="R-SYN",
        policy_doc_hashes={"DOC-POL-1": "sha256:" + "b" * 64},
        restricted_by_state={"CA": [CriterionTemplate.emr_band]},
    )
    assert not res.should_freeze
    assert res.has_restricted
    emr = next(c for c in res.criteria_set.criteria if c.template == CriterionTemplate.emr_band)
    assert emr.info_only
    assert any(f.type == "criterion_restricted" for f in res.findings)
    assert any(
        oi.reason_code == OpenItemReason.POLICY_DECISION_NEEDED and oi.blocking
        for oi in res.open_items
    )


def test_criteria_builder_rejects_unknown_override_key() -> None:
    cfg = load_config(CONFIG_ROOT, "prequal_default_us")
    task = BuildCriteriaSetTask(
        policy_document_ids=["DOC-POL-1"],
        trade_scope=TradeScope(work_states=["VA"]),
        policy_profile_id="prequal_default_us",
        override_thresholds={"unknown.threshold": Decimal(1)},
    )
    with pytest.raises(ValueError, match="Unknown policy override keys"):
        build_criteria_set(
            [],
            cfg,
            task,
            criteria_set_id="CS-BAD",
            version=1,
            package_id="PKG",
            jurisdiction_profile_id="us_va",
            result_id="R-BAD",
            policy_doc_hashes={},
        )
