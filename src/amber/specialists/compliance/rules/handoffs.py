from typing import Annotated, Literal

from pydantic import Field

from amber.core.contract.envelope import HandoffRequest
from amber.core.contract.tasks.compliance import EquipmentClass, FindingId, StrictModel
from amber.specialists.compliance.rules.ids import REVIEW_REQUESTED, SC_HO_1, SC_HO_2


class ScHo1Item(StrictModel):
    item_id: str
    compliance_result_id: str
    submittal_id: str


class ScHo1Task(StrictModel):
    items: Annotated[list[ScHo1Item], Field(min_length=1)]


class ScHo2Task(StrictModel):
    item_id: str
    equipment_class: EquipmentClass
    requirement_set_id: str
    reason: Literal["DEVIATION_FOUND"] = "DEVIATION_FOUND"
    unmet_requirement_ids: Annotated[list[str], Field(min_length=1)]
    origin_finding_ids: list[FindingId] = Field(default_factory=list)


class ReviewRequestTask(StrictModel):
    target_finding_ids: Annotated[list[FindingId], Field(min_length=1, max_length=40)]
    trigger_codes: list[Literal["TR-6"]] = Field(default_factory=lambda: ["TR-6"])


def build_sc_ho1(items: list[dict], finding_ids: list[str]) -> HandoffRequest:
    payload = ScHo1Task.model_validate({"items": items}).model_dump(mode="json")
    return HandoffRequest(
        target_specialist="schedule_delivery_risk",
        tool="schedule_risk.assess_delivery_risk",
        task=payload,
        reason_code=SC_HO_1,
        finding_ids=finding_ids,
        mode="same_run",
    )


def build_sc_ho2(
    *,
    item_id: str,
    equipment_class: EquipmentClass,
    requirement_set_id: str,
    unmet_requirement_ids: list[str],
    origin_finding_ids: list[str],
) -> HandoffRequest:
    task = ScHo2Task(
        item_id=item_id,
        equipment_class=equipment_class,
        requirement_set_id=requirement_set_id,
        unmet_requirement_ids=unmet_requirement_ids,
        origin_finding_ids=origin_finding_ids,
    )
    return HandoffRequest(
        target_specialist="product_discovery",
        tool="product_discovery.find_alternatives",
        task=task.model_dump(mode="json"),
        reason_code=SC_HO_2,
        finding_ids=origin_finding_ids,
        mode="follow_up",
    )


def build_review_request(target_finding_ids: list[str]) -> HandoffRequest:
    task = ReviewRequestTask(target_finding_ids=target_finding_ids)
    return HandoffRequest(
        target_specialist="reviewer_challenger",
        tool="reviewer.review_findings",
        task=task.model_dump(mode="json"),
        reason_code=REVIEW_REQUESTED,
        finding_ids=target_finding_ids,
        mode="same_run",
    )
