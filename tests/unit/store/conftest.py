"""Store fixtures: a migrated SQLite WAL database per test, the writer started."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest_asyncio

from amber.core.contract.envelope import Envelope
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.finding import Confidence, Finding, Value
from amber.core.contract.ids import evidence_id, finding_id, result_id, subject_key
from amber.core.contract.registries import DataClass, EvidenceSide, EvidenceTier
from amber.core.store import EventContext, Store, open_store, sqlite_url
from tests.fakes import FakeClock

T0 = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)


@pytest_asyncio.fixture
async def store(tmp_path: Path) -> AsyncIterator[Store]:
    s = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        yield s
    finally:
        await s.stop()
        s.close()


def clock() -> FakeClock:
    return FakeClock(T0)


def event_ctx(
    scope_id: str = "S-OWNER", run_id: str = "RUN-1", c: FakeClock | None = None
) -> EventContext:
    return EventContext(
        run_id=run_id,
        request_id="REQ-1",
        correlation_id="COR-1",
        scope_id=scope_id,
        clock=c or clock(),
        span_id="SPAN-1",
    )


def make_evidence(
    quote: str, *, data_class: DataClass | None = None, document_id: str = "DOC-1"
) -> Evidence:
    return Evidence(
        evidence_id=evidence_id({"quote": quote, "doc": document_id}),
        tier=EvidenceTier.DOCUMENT_TABLE,
        side=EvidenceSide.BID,
        document_id=document_id,
        document_version_hash="vh-" + document_id,
        locator=Locator(page=1, bbox=None, table_id="T1", row=1, col=2),
        content_hash=hashlib.sha256(quote.encode()).hexdigest(),
        quote=quote,
        verified=True,
        data_class=data_class,
    )


def make_finding(
    ftype: str,
    subject: str,
    evidence: Sequence[Evidence] = (),
    *,
    values: Sequence[Value] = (),
    payload: dict[str, Any] | None = None,
    statement: str = "a finding",
) -> Finding:
    ev_ids = [e.evidence_id for e in evidence]
    subject_ids = {"subject": subject}
    return Finding(
        finding_id=finding_id(ftype, subject_ids, ev_ids),
        subject_key=subject_key("test", subject_ids),
        type=ftype,
        statement=statement,
        severity="info",
        values=list(values),
        confidence=Confidence(
            band="high", kind="extraction", calibration="uncalibrated", method="t"
        ),
        evidence_ids=ev_ids,
        payload=payload or {},
    )


def make_envelope(
    findings: Sequence[Finding], evidence: Sequence[Evidence], *, request_id: str = "REQ-1"
) -> Envelope:
    return Envelope.model_validate(
        {
            "schema_version": "1.0.0",
            "request_id": request_id,
            "correlation_id": "COR-1",
            "result_id": result_id({"f": [f.finding_id for f in findings]}, request_id),
            "specialist": {"id": "bid_leveling", "version": "0.1.0"},
            "model_runtime": None,
            "status": "complete",
            "summary": "test result",
            "findings": [f.model_dump(mode="json") for f in findings],
            "evidence": [e.model_dump(mode="json") for e in evidence],
            "open_items": [],
            "handoff_requests": [],
            "assumptions": [],
            "checks_run": [],
            "depends_on": [],
            "as_of": None,
            "valid_until": None,
            "created_at": T0.isoformat(),
            "review": {"status": "NOT_REQUIRED", "reviewer_role": None},
            "errors": [],
            "run": {
                "run_id": "RUN-1",
                "prompt_version": "p1",
                "rule_pack_version": "r1",
                "egress_log_ref": None,
                "mode": "pipeline",
                "budget_used": {},
                "duration_ms": 1,
                "cost_estimate": None,
                "profile_hash": "ph",
                "weights_sha256": None,
                "capability_downgrade": False,
                "reviewer_same_family": False,
            },
        }
    )
