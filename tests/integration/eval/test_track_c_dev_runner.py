"""Regression coverage for the Track C dev runner's case setup."""

import pytest

from amber.eval.ablations import RunConfig
from amber.eval.scorers.prequal import score_prequal
from amber.generator.case import Family
from amber.generator.families.lead_time.f1_clean_quote import FAMILY as lead_time
from amber.generator.families.prequal.insurance import FAMILY as prequal
from amber.generator.families.prequal.licence import FAMILY as licence
from amber.generator.families.prequal.registry import EXACT_EXCLUSION_V2, RegistryParams
from amber.generator.families.prequal.registry import FAMILY as sam_exclusion
from amber.generator.families.vendor_discovery.recheck import FAMILY as vendor_discovery
from amber.generator.families.vendor_discovery.resolve import FAMILY as resolve_entity
from tests.integration.eval.track_c_plugin import run_track_c

_PIPELINE = RunConfig(mode="pipeline", profile="cloud")


@pytest.mark.asyncio
@pytest.mark.parametrize("family", [lead_time, vendor_discovery, licence, resolve_entity])
async def test_dev_runner_supports_generated_cases(family: Family) -> None:
    case = family.generate(0, family.params_model())
    result = await run_track_c(case, _PIPELINE, 1)
    assert result.envelope.status != "error", result.envelope.errors


@pytest.mark.asyncio
async def test_dev_prequal_exercises_the_criterion_with_the_original_pdf() -> None:
    case = prequal.generate(0, prequal.params_model())
    result = await run_track_c(case, _PIPELINE, 1)
    findings = {finding.type: finding for finding in result.envelope.findings}
    criterion = findings["criterion_result"]
    assert criterion.payload["criterion_id"] == "CS-PQ-0000/insurance_dates/01"
    assert criterion.evidence_ids
    assert all(evidence.verified for evidence in result.envelope.evidence)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("family", "finding_type"),
    [
        (vendor_discovery, "vendor_discovery.entity_status_changed"),
        (sam_exclusion, "registry_exclusion_hit"),
    ],
)
async def test_dev_runner_verifies_generated_registry_observations(
    family: Family, finding_type: str
) -> None:
    case = family.generate(0, family.params_model())
    result = await run_track_c(case, _PIPELINE, 1)
    (finding,) = [item for item in result.envelope.findings if item.type == finding_type]
    verified = {item.evidence_id for item in result.envelope.evidence if item.verified}
    assert finding.evidence_ids
    assert set(finding.evidence_ids) <= verified


@pytest.mark.asyncio
async def test_dev_runner_keeps_a_name_only_exclusion_as_a_possible_match() -> None:
    case = sam_exclusion.generate(1, RegistryParams(issue="PQ-PI-REG-02"))
    result = await run_track_c(case, _PIPELINE, 1)
    findings = {finding.type: finding for finding in result.envelope.findings}
    assert "registry_exclusion_hit" not in findings
    match = findings["registry_possible_match"]
    assert match.payload["identifier_agreement"] is False
    verified = {item.evidence_id for item in result.envelope.evidence if item.verified}
    assert match.evidence_ids
    assert set(match.evidence_ids) <= verified
    assert any(
        item.reason_code == "POSSIBLE_MATCH" and not item.blocking
        for item in result.envelope.open_items
    )


@pytest.mark.asyncio
async def test_versioned_exact_exclusion_scores_registry_hit_and_criterion() -> None:
    case = EXACT_EXCLUSION_V2.generate(0, EXACT_EXCLUSION_V2.params_model())
    original = sam_exclusion.generate(0, sam_exclusion.params_model())
    assert original.key.rows[0].fields == {"criterion_status": "not_met"}
    assert case.family != original.family
    assert case.case_id != original.case_id

    result = await run_track_c(case, _PIPELINE, 1)
    scores = {item.subject_key: item for item in score_prequal(case, result.envelope)}
    assert {row.finding_type for row in case.key.rows} == {
        "registry_exclusion_hit",
        "criterion_result",
        "vendor_screen_summary",
    }
    for row in case.key.rows:
        score = scores[row.subject_key]
        assert score.correct is True, (row, score)
        assert not score.dangerous_error
