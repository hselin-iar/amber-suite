from decimal import Decimal
from typing import get_args

import pytest

from amber.core.contract.tasks.compliance import Verdict
from amber.specialists.compliance.models import (
    ClaimDraft,
    ClaimRecord,
    Identity,
    RuleContext,
    RuleEffect,
    RunState,
)
from amber.specialists.compliance.rules.admissibility import apply_identity, apply_sc6
from amber.specialists.compliance.rules.release import apply_sc7
from amber.specialists.compliance.rules.verdict import is_downgrade, validate_effect


def test_rules_only_downgrade():
    verdicts: tuple[Verdict, ...] = get_args(Verdict)
    terminal = {"missing_evidence", "cannot_assess"}
    for original in verdicts:
        for candidate in verdicts:
            assert is_downgrade(original, candidate) == (
                original == candidate or (original not in terminal and candidate in terminal)
            )

    claim = ClaimRecord(
        claim_id="CL-1",
        draft=ClaimDraft(
            document_id="DOC-1",
            evidence_id="E-1",
            document_type="other",
            identity=Identity(maker="Maker", model="Model-1", options=[], serial=None),
            parameter="rated_output_power",
            value="claim",
            unit=None,
            is_assertion_only=True,
        ),
        evidence_rank=1,
        evidence_tier="document_text",
        admissible=True,
        inadmissible_reason=None,
        extraction_route="text",
        agreement=Decimal("1"),
        normalized_value=None,
        canonical_unit=None,
        unverified=False,
    )
    state = RunState(
        tool="check_candidate",
        task={},
        claims={claim.claim_id: claim},
    )
    effect = apply_sc6(state, RuleContext())
    assert effect.checks[0].result == "fail"
    validate_effect(effect, {})

    effect = apply_sc7(
        {"pair-1": "compliant"},
        {"pair-1": ["E-REQ"]},
        {"pair-1": ["E-CLAIM"]},
        set(),
    )
    assert effect.verdict_overrides == {"pair-1": "missing_evidence"}
    validate_effect(effect, {"pair-1": "compliant"})

    upgrade = RuleEffect(rule_id="test", verdict_overrides={"pair-1": "deviation_declared"})
    with pytest.raises(ValueError, match="may not raise"):
        validate_effect(upgrade, {"pair-1": "compliant"})


def test_j6_identity_mismatch_emits_blocking_finding():
    claims: dict[str, ClaimRecord] = {}
    for claim_id, document_id, model in (
        ("CL-1", "DOC-1", "MODEL-A"),
        ("CL-2", "DOC-2", "MODEL-A"),
        ("CL-3", "DOC-3", "MODEL-B"),
    ):
        claims[claim_id] = ClaimRecord(
            claim_id=claim_id,
            draft=ClaimDraft(
                document_id=document_id,
                evidence_id=f"E-{claim_id}",
                document_type="other",
                identity=Identity(maker="Acme", model=model, options=[], serial=None),
                parameter="rated_output_power",
                value="100",
                unit="kW",
            ),
            evidence_rank=1,
            evidence_tier="document_text",
            admissible=True,
            inadmissible_reason=None,
            extraction_route="text",
            agreement=Decimal("1"),
            normalized_value=None,
            canonical_unit="kW",
            unverified=False,
        )
    state = RunState(
        tool="check_candidate",
        task={
            "product_ref": {
                "document_id": "DOC-1",
                "locator": {"page": 1, "bbox": None},
            }
        },
        claims=claims,
    )
    ctx = RuleContext(rulepack={"identity": {"ratio_min": {"value": 90}}})

    effect = apply_identity(state, ctx)

    assert effect.rule_id == "J6"
    assert len(effect.finding_drafts) == 1
    mismatch = effect.finding_drafts[0]
    assert mismatch.type == "document_identity_mismatch"
    assert mismatch.severity == "blocking"
    assert mismatch.evidence_ids == ["E-CL-1", "E-CL-3"]
    assert mismatch.payload["document_ids"] == ["DOC-1", "DOC-3"]
    assert mismatch.payload["field_differing"] == "model"


def test_j6_rejects_out_of_range_threshold_without_claims():
    state = RunState(tool="check_candidate", task={})
    ctx = RuleContext(rulepack={"identity": {"ratio_min": {"value": 101}}})

    with pytest.raises(ValueError, match="between 0 and 100"):
        apply_identity(state, ctx)


def test_j6_mismatch_includes_all_document_claim_evidence():
    claims: dict[str, ClaimRecord] = {}
    for claim_id, document_id, model in (
        ("CL-1", "DOC-1", "MODEL-A"),
        ("CL-2", "DOC-1", "MODEL-A"),
        ("CL-3", "DOC-2", "MODEL-B"),
        ("CL-4", "DOC-2", "MODEL-B"),
    ):
        claims[claim_id] = ClaimRecord(
            claim_id=claim_id,
            draft=ClaimDraft(
                document_id=document_id,
                evidence_id=f"E-{claim_id}",
                document_type="other",
                identity=Identity(maker="Acme", model=model, options=[], serial=None),
                parameter="rated_output_power",
                value="100",
                unit="kW",
            ),
            evidence_rank=1,
            evidence_tier="document_text",
            admissible=True,
            inadmissible_reason=None,
            extraction_route="text",
            agreement=Decimal("1"),
            normalized_value=None,
            canonical_unit="kW",
            unverified=False,
        )

    state = RunState(
        tool="check_candidate",
        task={},
        claims=claims,
    )
    ctx = RuleContext(rulepack={"identity": {"ratio_min": {"value": 90}}})

    effect = apply_identity(state, ctx)

    assert len(effect.finding_drafts) == 1
    assert effect.finding_drafts[0].evidence_ids == [
        "E-CL-1",
        "E-CL-2",
        "E-CL-3",
        "E-CL-4",
    ]


def test_j6_does_not_raise_for_multiple_identities_within_one_document():
    claims: dict[str, ClaimRecord] = {}
    for claim_id, model in (
        ("CL-1", "MODEL-A"),
        ("CL-2", "MODEL-B"),
    ):
        claims[claim_id] = ClaimRecord(
            claim_id=claim_id,
            draft=ClaimDraft(
                document_id="DOC-1",
                evidence_id=f"E-{claim_id}",
                document_type="other",
                identity=Identity(maker="Acme", model=model, options=[], serial=None),
                parameter="rated_output_power",
                value="100",
                unit="kW",
            ),
            evidence_rank=1,
            evidence_tier="document_text",
            admissible=True,
            inadmissible_reason=None,
            extraction_route="text",
            agreement=Decimal("1"),
            normalized_value=None,
            canonical_unit="kW",
            unverified=False,
        )

    state = RunState(
        tool="check_candidate",
        task={},
        claims=claims,
    )
    ctx = RuleContext(rulepack={"identity": {"ratio_min": {"value": 90}}})

    effect = apply_identity(state, ctx)

    assert effect.finding_drafts == []
