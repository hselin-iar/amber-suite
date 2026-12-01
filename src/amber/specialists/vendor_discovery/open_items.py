"""Construct discovery requests for human identity review."""

from collections.abc import Sequence

from amber.core.contract import OpenItem
from amber.core.contract.registries import OpenItemReason
from amber.core.contract.tasks.vendor_discovery import IdentityConfirmationDecision


def possible_match_open_item(
    open_item_id: str,
    tool: str,
    finding_ids: Sequence[str],
) -> OpenItem:
    role = "vendor_master_data_owner"
    return OpenItem(
        open_item_id=open_item_id,
        reason_code=OpenItemReason.POSSIBLE_MATCH,
        needed="Identity confirmation",
        from_role=role,
        question="Do these records describe the same entity?",
        answer_schema=IdentityConfirmationDecision.model_json_schema(),
        blocking=tool in ("vendor_discovery.resolve_entity", "vendor_discovery.recheck_entities"),
        deadline=None,
        finding_ids=list(finding_ids),
        owner_role=role,
    )
