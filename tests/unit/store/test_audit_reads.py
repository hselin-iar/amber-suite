"""Read-only methods `deployment.audit_run` uses: events and stored envelopes by ref, receipts
by window, capture summaries."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import insert

from amber.core.contract.evidence import FetchReceipt
from amber.core.store import Store
from amber.core.store.errors import ScopeViolation
from amber.core.store.repos import FetchReceiptRepo, ResultRepo, RunEventRepo
from amber.core.store.repos.deployment import CaptureSummaryRepo
from amber.core.store.schema_deployment import capture_summary
from amber.core.store.scope import ScopeGuard
from tests.unit.store.conftest import T0, event_ctx, make_envelope

pytestmark = pytest.mark.asyncio

OWNER = ScopeGuard(scope_ids=frozenset({"S-OWNER"}), price_view=False)
SYSTEM = ScopeGuard.system_scan()


async def test_events_by_ref_are_scoped(store: Store) -> None:
    repo = RunEventRepo(store)
    progress = {"call_id": "c", "done": 1, "total": 1, "unit": "item"}
    await repo.append(OWNER, event_ctx().event("tool.progress", progress))
    assert len(repo.by_ref(SYSTEM, request_id="REQ-1")) == 1
    assert len(repo.by_ref(OWNER, correlation_id="COR-1")) == 1
    other = ScopeGuard(scope_ids=frozenset({"S-OTHER"}), price_view=False)
    assert repo.by_ref(other, correlation_id="COR-1") == []
    assert repo.by_ref(SYSTEM, request_id="REQ-2") == []
    with pytest.raises(ValueError, match="exactly one"):
        repo.by_ref(SYSTEM)


async def test_stored_envelopes_need_system_scope(store: Store) -> None:
    repo = ResultRepo(store)
    env = make_envelope([], [])
    await repo.save(OWNER, "S-OWNER", env)
    [(result_id, scope, body)] = repo.stored_by_ref(SYSTEM, correlation_id="COR-1")
    assert (result_id, scope, body["request_id"]) == (env.result_id, "S-OWNER", "REQ-1")
    assert repo.stored_by_ref(SYSTEM, request_id="REQ-2") == []
    with pytest.raises(ScopeViolation):
        repo.stored_by_ref(OWNER, request_id="REQ-1")


async def test_receipts_fetched_between_is_inclusive(store: Store) -> None:
    repo = FetchReceiptRepo(store)
    for i in range(3):
        await repo.add(
            FetchReceipt(
                receipt_id=f"FR-{i}",
                url="https://maker.example/a",
                final_url="https://maker.example/a",
                http_status=200,
                fetched_at=T0 + timedelta(minutes=i),
                content_hash="h",
                warc_record_id=None,
                provider="http",
                terms_decision="allowed",
                liveness_checked_at=None,
            )
        )
    found = repo.fetched_between(T0, T0 + timedelta(minutes=1))
    assert [r.receipt_id for r in found] == ["FR-0", "FR-1"]


async def _capture(store: Store, capture_id: str, sha: str) -> None:
    values: dict[str, Any] = {
        "capture_id": capture_id,
        "host_os": "linux",
        "tool": "tcpdump",
        "window_start": T0,
        "window_end": T0 + timedelta(hours=1),
        "interfaces": ["eth0"],
        "filter": "ip",
        "compose_cidrs": [],
        "non_local_packets": 0,
        "host_background_packets": 0,
        "edge_drop_counter": None,
        "file_sha256": sha,
    }
    await store.write(lambda c: c.execute(insert(capture_summary).values(**values)))


async def test_capture_summary_by_id_or_file_hash(store: Store) -> None:
    repo = CaptureSummaryRepo(store)
    sha = "sha256:" + "a" * 64
    await _capture(store, "CAP-1", sha)
    for ref in ("capture:CAP-1", sha):
        found = repo.get(ref)
        assert found is not None
        assert found.capture_id == "CAP-1"
    assert repo.get("capture:NOPE") is None
    await _capture(store, "CAP-2", sha)
    assert repo.get(sha) is None  # two rows share the hash: not identified
    await _capture(store, "CAP-BAD", "not-a-hash")
    with pytest.raises(ValidationError):
        repo.get("capture:CAP-BAD")
