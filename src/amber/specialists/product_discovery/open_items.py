"""Form evidence requests for product-discovery review."""

from collections.abc import Sequence

from amber.core.contract import OpenItem
from amber.core.contract.registries import OpenItemReason


def evidence_open_item(
    item_id: str,
    reason: OpenItemReason,
    *,
    needed: str,
    question: str,
    owner: str,
    blocking: bool,
    finding_ids: Sequence[str],
) -> OpenItem:
    return OpenItem(
        open_item_id=item_id,
        reason_code=reason,
        needed=needed,
        from_role=owner,
        question=question,
        answer_schema={"type": "object", "properties": {"document_id": {"type": "string"}}},
        blocking=blocking,
        deadline=None,
        finding_ids=list(finding_ids),
        owner_role=owner,
    )
