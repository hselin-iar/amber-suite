"""Decide the envelope status from pre-qualification run facts."""

from amber.core.contract.base import Status


def decide_envelope_status(
    *,
    error: bool = False,
    blocked: bool = False,
    blocking_open_item: bool = False,
    assessable: bool = True,
    limited: bool = False,
) -> Status:
    if error:
        return "error"
    if blocked:
        return "blocked"
    if blocking_open_item:
        return "needs_human"
    if not assessable:
        return "abstained"
    if limited:
        return "partial"
    return "complete"
