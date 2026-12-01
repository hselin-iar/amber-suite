from datetime import UTC, datetime
from decimal import Decimal

from amber.core.contract.tasks.prequal import CriterionTemplate, TradeScope
from amber.specialists.prequal.domain.criteria_hash import criteria_set_hash
from amber.specialists.prequal.domain.size_band import SizeBandCfg, size_band_for
from amber.specialists.prequal.models import CriteriaSet, Criterion


def test_criteria_hash_ignores_workflow_fields_and_detects_threshold_edits() -> None:
    criterion = Criterion(
        criterion_id="synthetic-criterion",
        criteria_set_id="synthetic-set",
        template=CriterionTemplate.insurance_limit,
        pqc_id="PQC-05",
        parameter="gl_each_occurrence_usd",
        operator=">=",
        threshold=Decimal(100),
        unit="USD",
        hard=False,
        required=True,
        source="policy_profile",
        basis="synthetic test policy",
    )
    cs = CriteriaSet(
        criteria_set_id="synthetic-set",
        package_id="synthetic-package",
        version=1,
        policy_profile_id="test",
        policy_profile_hash="sha256:fixture",
        jurisdiction_profile_id="test",
        work_states=("VA",),
        package_value_usd=None,
        naics_code=None,
        trade_scope=TradeScope(work_states=["VA"]),
        criteria=(criterion,),
        source_document_hashes={"d1": "sha256:one", "d2": "sha256:two"},
        restricted_templates={},
        frozen_at=None,
        hash=None,
        created_by_result_id="synthetic-result",
    )
    same = cs.model_copy(
        update={
            "source_document_hashes": {"d2": "sha256:two", "d1": "sha256:one"},
            "frozen_at": datetime(2026, 11, 29, tzinfo=UTC),
        }
    )
    assert criteria_set_hash(cs) == criteria_set_hash(same)
    updated = criterion.model_copy(update={"threshold": Decimal(101)})
    assert criteria_set_hash(cs) != criteria_set_hash(
        cs.model_copy(update={"criteria": (updated,)})
    )


def test_size_band_edges() -> None:
    cfg = SizeBandCfg(Decimal(1000000), Decimal(5000000), Decimal(25000000))
    assert size_band_for(None, cfg) == "UNSPECIFIED"
    assert size_band_for(Decimal(999999), cfg) == "USD_0_1M"
    assert size_band_for(Decimal(1000000), cfg) == "USD_1M_5M"
    assert size_band_for(Decimal(5000000), cfg) == "USD_5M_25M"
    assert size_band_for(Decimal(25000000), cfg) == "USD_25M_PLUS"
