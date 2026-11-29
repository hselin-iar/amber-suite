"""Alembic flow (DOC4 A3 done-when and SP2): `make db-upgrade` on an empty DB, one baseline,
no drift between `schema.metadata` and the migrated database, and a specialist's
`schema_<x>.py` plus its revision applying on SQLite WAL."""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, insert, inspect, select

from amber.core.store import Store, migrate, sqlite_url
from amber.core.store.migrate import MIGRATIONS_DIR, heads
from amber.core.store.schema import metadata

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE_VERSIONS = Path(__file__).resolve().parent / "example" / "versions"


def _core_only(obj: Any, name: str | None, type_: str, *_: Any) -> bool:
    table = obj if type_ == "table" else getattr(obj, "table", None)
    table_name = name if type_ == "table" else getattr(table, "name", "")
    return not str(table_name).startswith("example_")


def _diff(url: str, include: Any = None) -> list[Any]:
    engine = create_engine(url)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"include_object": include} if include else {})
        diff = compare_metadata(ctx, metadata)
    engine.dispose()
    return diff


def test_make_db_upgrade_is_clean_on_an_empty_db(tmp_path: Path) -> None:
    db = tmp_path / "fresh" / "amber.db"
    make = shutil.which("make")
    assert make is not None
    env = {**os.environ, "AMBER_DB_URL": sqlite_url(db)}
    out = subprocess.run(
        [make, "db-upgrade"], cwd=ROOT, env=env, capture_output=True, text=True, check=False
    )
    assert out.returncode == 0, out.stdout + out.stderr
    assert "0001_baseline" in out.stdout
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [
            ("0001_baseline",)
        ]
    # Idempotent: a second upgrade is a no-op.
    again = subprocess.run(
        [make, "db-upgrade"], cwd=ROOT, env=env, capture_output=True, text=True, check=False
    )
    assert again.returncode == 0, again.stderr


def test_one_baseline_revision_and_no_drift_from_schema(tmp_path: Path) -> None:
    revisions = sorted(p.name for p in (MIGRATIONS_DIR / "versions").glob("*.py"))
    assert revisions == ["0001_baseline.py"]
    assert heads() == ["0001_baseline"]
    url = sqlite_url(tmp_path / "amber.db")
    migrate(url)
    assert _diff(url, _core_only) == []
    names = set(inspect(create_engine(url)).get_table_names())
    core = {name for name in metadata.tables if not name.startswith("example_")}
    assert core <= names


@pytest.mark.asyncio
async def test_specialist_schema_module_and_revision_apply_on_wal(tmp_path: Path) -> None:
    from tests.integration.store.example.schema_example import example_note

    url = sqlite_url(tmp_path / "amber.db")
    migrate(url, extra_version_locations=[EXAMPLE_VERSIONS])
    assert heads([EXAMPLE_VERSIONS]) == ["0002_example"]
    assert _diff(url) == []  # core + example metadata both match the database

    store = Store(url)
    await store.start()
    try:
        await store.write(
            lambda conn: conn.execute(
                insert(example_note).values(scope_id="S-1", result_id="R-1", body="hello")
            )
        )
        with store.read() as conn:
            assert conn.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
            assert conn.execute(select(example_note.c.body)).scalars().all() == ["hello"]
    finally:
        await store.stop()
        store.close()
