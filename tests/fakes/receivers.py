"""Fake receivers for seam tests until SP5/SP9 (DOC4 A8 stub strategy).

Each fake is a `BaseSpecialist` subclass whose tools are the receiver's REAL task models from
`amber.core.contract.tasks.<folder>`, so `coordinator.handoffs.route` validates a handoff exactly
as it will against the registered specialist. A really registered specialist always wins.
Tool names and models: the module's `TASK_MODELS` map where it has one, otherwise the tool names of
the receiver's DOC3 (lead_time and prequal publish no map yet).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from amber.core.contract.base import SpecialistId, StrictModel
from amber.core.contract.tasks import (
    bid_leveling,
    compliance,
    lead_time,
    prequal,
    product_discovery,
    reviewer,
    schedule_risk,
    vendor_discovery,
)
from amber.core.specialist import SPECIALISTS, BaseSpecialist, ToolEntry

__all__ = ["RECEIVER_TASKS", "receiver_registry"]


RECEIVER_TASKS: Mapping[SpecialistId, Mapping[str, type[StrictModel]]] = {
    "bid_leveling": bid_leveling.TOOL_TASKS,
    "spec_submittal_compliance": {
        "compliance.build_requirement_set": compliance.BuildRequirementSetTask,
        "compliance.check_submittal": compliance.CheckSubmittalTask,
        "compliance.check_candidate": compliance.CheckCandidateTask,
    },
    "schedule_delivery_risk": schedule_risk.TOOL_TASKS,
    "product_discovery": product_discovery.TASK_MODELS,
    "vendor_discovery": vendor_discovery.TASK_MODELS,
    # DOC3-lead_time_prediction tool names
    "lead_time_prediction": {
        "lead_time.estimate_lead_time": lead_time.EstimateLeadTimeTask,
        "lead_time.check_quote": lead_time.CheckQuoteTask,
    },
    # DOC3-vendor_prequalification tool names
    "vendor_prequalification": {
        "prequal.build_criteria_set": prequal.BuildCriteriaSetTask,
        "prequal.assess_vendors": prequal.AssessVendorsTask,
        "prequal.check_expiry": prequal.CheckExpiryTask,
    },
    "reviewer_challenger": {
        "reviewer.review_findings": reviewer.ReviewFindingsTask,
        "reviewer.challenge_pairwise": reviewer.ChallengePairwiseTask,
    },
}


def _fake(
    specialist_id: SpecialistId, tasks: Mapping[str, type[StrictModel]]
) -> type[BaseSpecialist]:
    class FakeReceiver(BaseSpecialist):
        id: ClassVar[SpecialistId] = specialist_id
        version: ClassVar[str] = "fake"
        tools: ClassVar[Mapping[str, ToolEntry]] = {
            name: ToolEntry(model, (), "small", f"fake receiver for {name}")
            for name, model in tasks.items()
        }

    FakeReceiver.__name__ = f"FakeReceiver_{specialist_id}"
    return FakeReceiver


def receiver_registry() -> dict[str, type[BaseSpecialist]]:
    # Import registered Track B specialists so SPECIALISTS contains real receivers where built.
    import amber.specialists.bid_leveling as _bl_mod
    import amber.specialists.compliance as _sc_mod
    import amber.specialists.reviewer as _rv_mod
    import amber.specialists.schedule_risk as _sr_mod

    _ = (_bl_mod, _sc_mod, _rv_mod, _sr_mod)

    out: dict[str, type[BaseSpecialist]] = {
        sid: _fake(sid, tasks) for sid, tasks in RECEIVER_TASKS.items()
    }
    out.update(SPECIALISTS)
    return out
