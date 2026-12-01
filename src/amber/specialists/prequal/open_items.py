"""Build document requests with the deadline and evidence references."""

from collections.abc import Sequence
from datetime import date
from typing import Literal

from amber.core.contract import OpenItem
from amber.core.contract.registries import OpenItemReason
from amber.core.contract.tasks.prequal import Milestone
from amber.specialists.prequal.domain.deadlines import open_item_deadline
from amber.specialists.prequal.drafts import document_request


def document_open_item(
    *,
    open_item_id: str,
    reason_code: Literal["DOCUMENT_MISSING", "DOCUMENT_STALE", "EXPIRY_BEFORE_MILESTONE"],
    company_id: str,
    document: str,
    reason: str,
    milestones: Sequence[Milestone],
    as_of: date,
    lead_days: int,
    finding_ids: Sequence[str],
    blocking: bool,
) -> OpenItem:
    return OpenItem(
        open_item_id=open_item_id,
        reason_code=OpenItemReason(reason_code),
        needed=f"{document} for {company_id}. {reason}",
        from_role="procurement_coordinator",
        question=document_request(company_id, document),
        answer_schema={"send_request": "boolean"},
        blocking=blocking,
        deadline=open_item_deadline(milestones, as_of, lead_days),
        finding_ids=list(finding_ids),
        owner_role="procurement_coordinator",
    )
