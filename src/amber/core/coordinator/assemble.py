"""Package envelope from node envelopes (DOC3-overall §3.8).

Status precedence: error > blocked > needs_human > partial > abstained > complete. A package is
`complete` only if every node is. Findings, evidence, open items, assumptions, checks and errors
are merged in plan order without duplicates; the coordinator adds its own open items (handoffs it
could not route, gated handoffs awaiting the operator) and checks (dropped or denied handoffs).
A pending gate is a human decision, so it makes the package `needs_human` (F3 block and resume).
Handoff requests are consumed by the coordinator and never passed up in the package.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from amber.core.contract.base import SCHEMA_VERSION, SpecialistId, Status
from amber.core.contract.envelope import (
    CheckRun,
    Envelope,
    ErrorItem,
    OpenItem,
    Request,
    Review,
    RunInfo,
    SpecialistRef,
)
from amber.core.contract.ids import result_id
from amber.core.errors import POLICY_CODES

__all__ = [
    "STATUS_PRECEDENCE",
    "CoordinatorNotes",
    "assemble_package",
    "entry_ref",
    "package_status",
]

STATUS_PRECEDENCE: tuple[Status, ...] = (
    "error",
    "blocked",
    "needs_human",
    "partial",
    "abstained",
    "complete",
)
_RANK = {status: rank for rank, status in enumerate(STATUS_PRECEDENCE)}


def package_status(statuses: Iterable[Status]) -> Status:
    """The most severe status by precedence; `complete` only if every one is complete."""
    seen = list(statuses)
    if not seen:
        raise ValueError("a package has at least one node")
    return min(seen, key=lambda s: _RANK[s])


@dataclass
class CoordinatorNotes:
    """What the coordinator itself adds to a package."""

    open_items: list[OpenItem] = field(default_factory=lambda: [])
    checks: list[CheckRun] = field(default_factory=lambda: [])
    errors: list[ErrorItem] = field(default_factory=lambda: [])
    pending_gates: int = 0
    summary_notes: list[str] = field(default_factory=lambda: [])
    """Lines the coordinator adds to the package summary (RC-4 strikes)."""


def _unique[T](items: Iterable[T], key: Callable[[T], Hashable]) -> list[T]:
    seen: set[Hashable] = set()
    out: list[T] = []
    for item in items:
        k = key(item)
        if k not in seen:
            seen.add(k)
            out.append(item)
    return out


def _sum_budget(envs: Sequence[Envelope]) -> dict[str, Any]:
    total: dict[str, Any] = {"tools": 0, "tokens": 0}
    for env in envs:
        used = env.run.budget_used
        total["tools"] += int(used.get("tools", 0) or 0)
        total["tokens"] += int(used.get("tokens", 0) or 0)
    return total


def _sum_cost(envs: Sequence[Envelope]) -> Decimal | None:
    costs = [e.run.cost_estimate for e in envs if e.run.cost_estimate is not None]
    return sum(costs, Decimal(0)) if costs else None


def assemble_package(
    request: Request,
    envelopes: Sequence[Envelope],
    notes: CoordinatorNotes,
    *,
    run_id: str,
    entry: SpecialistRef,
    profile_hash: str,
    mode: str,
    started: datetime,
    now: datetime,
) -> Envelope:
    statuses: list[Status] = [e.status for e in envelopes]
    if notes.errors:
        statuses.append("error" if any(not _policy(e) for e in notes.errors) else "blocked")
    if notes.pending_gates or any(o.blocking for o in notes.open_items):
        statuses.append("needs_human")
    if any(c.check_id == "BUDGET_EXHAUSTED" for c in notes.checks):
        statuses.append("partial")
    status = package_status(statuses or ["error"])
    findings = _unique((f for e in envelopes for f in e.findings), lambda f: f.finding_id)
    evidence = _unique((v for e in envelopes for v in e.evidence), lambda v: v.evidence_id)
    open_items = _unique(
        [*(o for e in envelopes for o in e.open_items), *notes.open_items],
        lambda o: o.open_item_id,
    )
    checks = _unique(
        [*(c for e in envelopes for c in e.checks_run), *notes.checks],
        lambda c: (c.check_id, c.location, c.message),
    )
    errors = [*(x for e in envelopes for x in e.errors), *notes.errors]
    depends = _unique(
        (d for e in envelopes for d in e.depends_on), lambda d: (d.kind, d.ref_id, d.version)
    )
    assumptions = [a for e in envelopes for a in e.assumptions]
    review_needed = status == "needs_human" or any(
        e.review.status in ("REQUIRED", "PENDING") for e in envelopes
    )
    as_of = max((e.as_of for e in envelopes if e.as_of is not None), default=None)
    valid = [e.valid_until for e in envelopes if e.valid_until is not None]
    run_mode = "pipeline" if mode == "pipeline" else "agentic"
    summary = (
        f"{len(envelopes)} specialist run(s): {len(findings)} finding(s), "
        f"{len(open_items)} open item(s); status {status}."
    )
    if notes.summary_notes:
        summary += " " + "; ".join(dict.fromkeys(notes.summary_notes)) + "."
    runtime = next((e.model_runtime for e in envelopes if e.model_runtime is not None), None)
    return Envelope(
        schema_version=SCHEMA_VERSION,
        request_id=request.request_id,
        correlation_id=request.correlation_id,
        result_id=result_id(
            {
                "status": status,
                "results": [e.result_id for e in envelopes],
                "open_items": [o.open_item_id for o in open_items],
            },
            {"request_id": request.request_id, "run_id": run_id},
        ),
        specialist=entry,
        model_runtime=runtime,
        status=status,
        summary=summary,
        findings=findings,
        evidence=evidence,
        open_items=open_items,
        handoff_requests=[],
        assumptions=assumptions,
        checks_run=checks,
        depends_on=depends,
        as_of=as_of,
        valid_until=min(valid) if valid else None,
        created_at=now,
        review=Review(status="REQUIRED" if review_needed else "NOT_REQUIRED", reviewer_role=None),
        errors=errors,
        run=RunInfo(
            run_id=run_id,
            prompt_version=",".join(sorted({e.run.prompt_version for e in envelopes})) or "n/a",
            rule_pack_version=",".join(sorted({e.run.rule_pack_version for e in envelopes}))
            or "n/a",
            egress_log_ref=None,
            mode=run_mode,
            budget_used=_sum_budget(envelopes),
            duration_ms=max(0, int((now - started).total_seconds() * 1000)),
            cost_estimate=_sum_cost(envelopes),
            profile_hash=profile_hash,
            weights_sha256=None,
            capability_downgrade=any(e.run.capability_downgrade for e in envelopes),
            reviewer_same_family=any(e.run.reviewer_same_family for e in envelopes),
        ),
    )


def _policy(error: ErrorItem) -> bool:
    return error.code in POLICY_CODES


def entry_ref(specialist: SpecialistId, version: str) -> SpecialistRef:
    return SpecialistRef(id=specialist, version=version)
