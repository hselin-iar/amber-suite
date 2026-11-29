from datetime import date
from typing import Literal

from pydantic import Field

from amber.core.contract.tasks.compliance import StrictModel
from amber.specialists.compliance.models import AddendumOp, RequirementRecord


class AddendumMeta(StrictModel):
    document_id: str
    issue_date: date
    addendum_number: int


class AddendumDiff(StrictModel):
    requirement_id: str
    old_status: str | None
    new_status: str
    addendum_document_id: str


class AddendumOrderAmbiguous(ValueError):
    pass


def order(addenda: list[AddendumMeta]) -> list[AddendumMeta]:
    seen_dates: set[tuple[date, int]] = set()
    for item in addenda:
        key = (item.issue_date, item.addendum_number)
        if key in seen_dates:
            raise AddendumOrderAmbiguous(
                f"duplicate addendum order key: {item.issue_date}/{item.addendum_number}"
            )
        seen_dates.add(key)
    return sorted(addenda, key=lambda item: (item.issue_date, item.addendum_number))


def apply(
    reqs: dict[str, RequirementRecord], ops: list[AddendumOp]
) -> tuple[dict[str, RequirementRecord], list[AddendumDiff]]:
    updated = dict(reqs)
    diffs: list[AddendumDiff] = []
    for operation in ops:
        if operation.op in ("modify", "delete"):
            target = operation.target_requirement_id
            if target is None or target not in updated:
                raise ValueError(f"{operation.op} addendum requires a known target requirement")
            current = updated[target]
            new_status: Literal["active", "superseded_by_addendum", "deleted_by_addendum"]
            if operation.op == "delete":
                new_status = "deleted_by_addendum"
                replacement = current.model_copy(
                    update={"status": new_status, "addendum_ref": operation.addendum_document_id}
                )
            else:
                if operation.new_draft is None:
                    raise ValueError("modify addendum requires new_draft")
                new_status = "active"
                replacement = current.model_copy(
                    update={
                        "draft": operation.new_draft,
                        "obligation": _obligation(operation.new_draft.obligation_word),
                        "canonical_unit": operation.new_draft.unit,
                        "normalized_value": None,
                        "status": new_status,
                        "addendum_ref": operation.addendum_document_id,
                    }
                )
            updated[target] = replacement
            diffs.append(
                AddendumDiff(
                    requirement_id=target,
                    old_status=current.status,
                    new_status=new_status,
                    addendum_document_id=operation.addendum_document_id,
                )
            )
            continue
        if operation.new_draft is None:
            raise ValueError("add addendum requires new_draft")
        if operation.target_requirement_id is None:
            raise ValueError(
                "add addendum requires a requirement ID resolved by the dictionary-backed requirements layer"
            )
        if operation.target_requirement_id in updated:
            raise ValueError("add addendum requirement ID already exists")
        draft = operation.new_draft
        requirement_set_id = next(
            (record.requirement_set_id for record in updated.values()), None
        )
        if requirement_set_id is None:
            raise ValueError("cannot add the first requirement without a requirement set")
        template = next(
            (record for record in updated.values() if record.draft.parameter == draft.parameter),
            None,
        )
        if template is None:
            raise ValueError(
                "add addendum requires safety and must-check classification from the dictionary"
            )
        if not draft.parameter:
            raise ValueError("addendum draft parameter is required")
        requirement_id = operation.target_requirement_id
        record = RequirementRecord(
            requirement_id=requirement_id,
            requirement_set_id=requirement_set_id,
            draft=draft,
            obligation=_obligation(draft.obligation_word),
            safety_class=template.safety_class,
            must_check=template.must_check,
            status="active",
            canonical_unit=draft.unit,
            normalized_value=None,
            addendum_ref=operation.addendum_document_id,
        )
        updated[requirement_id] = record
        diffs.append(
            AddendumDiff(
                requirement_id=requirement_id,
                old_status=None,
                new_status="active",
                addendum_document_id=operation.addendum_document_id,
            )
        )
    return updated, diffs


def _obligation(word: str) -> Literal["required", "preferred", "informational"]:
    if word in ("shall", "must", "minimum", "maximum"):
        return "required"
    if word == "should":
        return "preferred"
    if word in ("may", "none"):
        return "informational"
    raise ValueError(f"unrecognized obligation word: {word!r}")
