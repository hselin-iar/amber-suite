from dataclasses import replace
from decimal import Decimal

import pytest

from amber.core.contract.base import TaskSize
from amber.specialists.vendor_discovery.specialist import VendorDiscoverySpecialist
from tests.integration.toy.toy import make_context


@pytest.mark.parametrize("size", ["small", "medium", "large"])
def test_pipeline_find_plan_does_not_partition_readers(size: TaskSize) -> None:
    ctx = replace(
        make_context({}).ctx,
        specialist_id="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        mode="pipeline",
        size=size,
    )
    plan = VendorDiscoverySpecialist().plan_core(ctx)
    assert plan.units is None
    (phase,) = plan.phases
    assert phase.name == "find"
    assert phase.toolset_phase == "find"
    assert phase.budget_share == Decimal(1)
    assert not phase.per_unit
    assert not phase.prompt_ids
