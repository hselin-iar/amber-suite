from pathlib import Path

import pytest
from sqlalchemy import inspect

from amber.core.store import EvidenceRowRepo, open_store, sqlite_url
from amber.core.store.schema import lt_quote_staging
from amber.specialists.lead_time.adapters.snapshot_rows import load_snapshot_rows

ROW = """{"row_id":"SYN-LT-ROW","source_id":"SYN-SOURCE","url":null,
"publisher":"Synthetic","original_source_key":"SYN-SOURCE",
"original_source_name":"Synthetic source","publish_date":null,
"as_of_start":"2026-11-01","as_of_end":"2026-11-29",
"retrieved_at":"2026-11-29T00:00:00Z","content_hash":"sha256:synthetic",
"page_quote":"Synthetic lead time is twelve weeks","equipment_class":"generator_diesel",
"size_band":"synthetic","construction":"standard","low_weeks":12,"high_weeks":12,
"point_value":true,"open_ended":false,"clock_start_event":"PO_PLACED",
"clock_end_event":"DELIVERED_TO_SITE","clock_phrase_quote":null,
"rank":"R1","tier":"T4A_REFERENCE_ROW","verified":true,"verifier_log":{}}"""


@pytest.mark.asyncio
async def test_snapshot_rows_validate_and_retry_on_wal(tmp_path: Path) -> None:
    fixture = tmp_path / "rows.jsonl"
    fixture.write_text(ROW.replace("\n", " ") + "\n", encoding="utf-8")
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        await store.write(lambda conn: lt_quote_staging.create(conn))
        repo = EvidenceRowRepo(store)
        assert await load_snapshot_rows(fixture, "SYN-LT-SNAPSHOT", repo) == 1
        assert await load_snapshot_rows(fixture, "SYN-LT-SNAPSHOT", repo) == 0
        (row,) = repo.by_class("generator_diesel")
        assert row.verified
        assert row.snapshot_id == "SYN-LT-SNAPSHOT"
        assert row.verifier_log is not None
        assert row.verifier_log["equipment_subclass"] == "generator_diesel"
        bad = tmp_path / "bad.jsonl"
        bad.write_bytes(fixture.read_bytes() + b'{"verified":false}\n')
        with pytest.raises(ValueError, match="line 2"):
            await load_snapshot_rows(bad, "SYN-LT-INVALID", repo)
        with store.read() as conn:
            assert conn.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
            assert inspect(conn).has_table("lt_quote_staging")
    finally:
        await store.stop()
        store.close()
