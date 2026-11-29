from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from amber.core.contract import Access
from amber.core.store import ScopeGuard, ScopeViolation, open_store, sqlite_url
from amber.core.store.schema import metadata
from amber.specialists.product_discovery.repo import ProductDiscoveryRepo, SearchTraceRec

pytestmark = pytest.mark.asyncio


async def test_repo_search_trace_scope_and_wal(tmp_path: Path) -> None:
    store = await open_store(sqlite_url(tmp_path / "pd.db"))
    try:
        guard = ScopeGuard.for_run(["SYN-OWNER"], Access(roles=[], price_view=False))
        repo = ProductDiscoveryRepo(store, guard, result_id="SYN-RESULT", tables=metadata.tables)
        trace = SearchTraceRec(
            run_id="SYN-RUN",
            query_hash=sha256(b"synthetic query").hexdigest(),
            query_fields=("class_term",),
            provider="snapshot",
            result_count=2,
            receipt_ids=("SYN-RECEIPT",),
        )
        created_at = datetime(2026, 11, 29, tzinfo=UTC)
        await repo.save_search_trace(trace, scope_id="SYN-OWNER", created_at=created_at)
        await repo.save_search_trace(trace, scope_id="SYN-OWNER", created_at=created_at)
        assert repo.load_search_traces("SYN-RUN", scope_id="SYN-OWNER") == [trace]
        with pytest.raises(ScopeViolation):
            repo.load_search_traces("SYN-RUN", scope_id="SYN-OTHER")
        with store.read() as connection:
            assert connection.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
            cols = {col["name"] for col in inspect(connection).get_columns("pd_search_trace")}
            assert not cols & {"url", "title", "snippet"}
            assert compare_metadata(MigrationContext.configure(connection), metadata) == []
    finally:
        await store.stop()
        store.close()
