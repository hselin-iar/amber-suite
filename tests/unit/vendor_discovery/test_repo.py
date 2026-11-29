from datetime import UTC, datetime
from pathlib import Path

import pytest

from amber.core.contract import Access
from amber.core.contract.tasks.vendor_discovery import EntityRecord
from amber.core.store import ScopeGuard, ScopeViolation, open_store, sqlite_url
from amber.core.store.schema import metadata
from amber.core.store.schema_vendor_discovery import TABLES
from amber.specialists.vendor_discovery.repo import VdRepo


@pytest.mark.asyncio
async def test_repo_cursor_is_monotonic_and_stated_records_omit_contacts(tmp_path: Path) -> None:
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        await store.write(lambda conn: metadata.create_all(conn, tables=list(TABLES)))
        guard = ScopeGuard.for_run(["SYN-OWNER"], Access(roles=[], price_view=False))
        repo = VdRepo(store, guard, tables=metadata.tables)
        at = datetime(2026, 11, 29, tzinfo=UTC)
        assert repo.load_cursor("SYN-OWNER") == 0
        await repo.advance_cursor("SYN-OWNER", 9, at=at)
        await repo.advance_cursor("SYN-OWNER", 5, at=at)
        assert repo.load_cursor("SYN-OWNER") == 9
        with pytest.raises(ScopeViolation):
            repo.load_cursor("SYN-OTHER")
        record = EntityRecord.model_validate(
            {
                "record_ref": "SYN-RECORD",
                "surface_name": "Synthetic Company",
                "phone_business": "5550100",
                "address_text": "Synthetic test address",
                "source_ref": {"url": "syn://fixture/vendor"},
            }
        )
        await repo.save_stated(
            "SYN-RUN", record, "SYN-RESULT", request_id="SYN-REQUEST", scope_id="SYN-OWNER"
        )
        with store.read() as conn:
            assert conn.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
            fields = conn.exec_driver_sql("SELECT * FROM vd_stated_record").mappings().one()
            assert "phone_business" not in fields
            assert "address_text" not in fields
    finally:
        await store.stop()
        store.close()
