from typing import Any, Literal

Status = Literal["complete", "partial", "abstained", "needs_human", "blocked", "error"]


def decide(
    *,
    status_floor: Status | None,
    budget_exhausted: bool,
    unchecked_requirement_ids: set[str],
    blocking_open_items: bool,
    errors: list[dict[str, Any]],
    findings_present: bool,
) -> tuple[Status, dict[str, Any]]:
    if status_floor not in (
        None,
        "complete",
        "partial",
        "abstained",
        "needs_human",
        "blocked",
        "error",
    ):
        raise ValueError(f"unknown status floor: {status_floor!r}")
    if errors and any(not item.get("retryable", False) for item in errors):
        return "error", {
            "status": "REQUIRED" if blocking_open_items else "NOT_REQUIRED",
            "reviewer_role": "submittal_reviewer" if blocking_open_items else None,
            "reason_codes": [],
            "decision_ref": None,
        }
    if status_floor in ("blocked", "error"):
        status: Status = status_floor
    elif status_floor == "partial":
        status = "partial"
    elif status_floor == "needs_human" or blocking_open_items:
        status = "needs_human"
    elif budget_exhausted or unchecked_requirement_ids:
        status = "partial"
    elif findings_present:
        status = "complete"
    else:
        status = "abstained"
    review: dict[str, Any] = {
        "status": "REQUIRED" if blocking_open_items else "NOT_REQUIRED",
        "reviewer_role": "submittal_reviewer" if blocking_open_items else None,
        "reason_codes": [],
        "decision_ref": None,
    }
    return status, review
