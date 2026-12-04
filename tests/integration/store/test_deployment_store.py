"""`a12_dp_store` (A12 12b): the deployment tables and `egress_log.channel`; the plain ADD COLUMN
keeps the baseline's append-only triggers, and the revision downgrades cleanly."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from alembic import command

from amber.core.store import sqlite_url
from amber.core.store.migrate import alembic_config, upgrade

DEPLOYMENT_TABLES = {
    "security_event",
    "deployment_profile",
    "hardware_profile",
    "smoke_test_result",
    "parity_report",
    "capture_summary",
}


def _tables(db: Path) -> set[str]:
    with sqlite3.connect(db) as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _egress_columns(db: Path) -> set[str]:
    with sqlite3.connect(db) as conn:
        return {r[1] for r in conn.execute("PRAGMA table_info(egress_log)")}


def test_head_has_the_deployment_tables_and_egress_log_stays_append_only(tmp_path: Path) -> None:
    db = tmp_path / "amber.db"
    upgrade(sqlite_url(db))
    assert _tables(db) >= DEPLOYMENT_TABLES
    assert "channel" in _egress_columns(db)
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO egress_log (seq, prev_hash, row_hash, ts, caller, destination, decision,"
            " channel) VALUES (1, 'p', 'h', '2026-12-04 12:00:00', 'eval', 'local:llm', 'allow',"
            " 'core.llm')"
        )
        conn.commit()
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("UPDATE egress_log SET channel = 'socket_hook'")
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM egress_log")


def test_downgrade_to_a10_removes_them_and_upgrade_restores(tmp_path: Path) -> None:
    db = tmp_path / "amber.db"
    url = sqlite_url(db)
    upgrade(url, "a12_dp_store")
    command.downgrade(alembic_config(url), "a10_rv_store")
    assert not DEPLOYMENT_TABLES & _tables(db)
    assert "channel" not in _egress_columns(db)
    upgrade(url, "a12_dp_store")
    assert _tables(db) >= DEPLOYMENT_TABLES
    assert "channel" in _egress_columns(db)


def _egress_triggers(db: Path) -> set[str]:
    with sqlite3.connect(db) as conn:
        return {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='egress_log'"
            )
        }


def test_downgrade_keeps_the_append_only_triggers(tmp_path: Path) -> None:
    db = tmp_path / "amber.db"
    url = sqlite_url(db)
    upgrade(url, "a12_dp_store")
    before = _egress_triggers(db)
    assert before == {"egress_log_no_update", "egress_log_no_delete"}
    command.downgrade(alembic_config(url), "a10_rv_store")
    assert _egress_triggers(db) == before


def test_downgrade_refuses_when_rows_carry_a_channel(tmp_path: Path) -> None:
    db = tmp_path / "amber.db"
    url = sqlite_url(db)
    upgrade(url, "a12_dp_store")
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO egress_log (seq, prev_hash, row_hash, ts, caller, destination, decision,"
            " channel) VALUES (1, 'p', 'h', '2026-12-04 12:00:00', 'eval', 'local:llm', 'allow',"
            " 'core.llm')"
        )
        conn.commit()
    with pytest.raises(RuntimeError, match="egress_log rows carry a channel"):
        command.downgrade(alembic_config(url), "a10_rv_store")
    assert "channel" in _egress_columns(db)
