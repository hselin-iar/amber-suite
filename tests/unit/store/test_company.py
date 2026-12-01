"""Company tables and the write-access contract (DOC3-vendor_discovery §P.12)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import Connection

from amber.core.contract.decisions import HumanDecision
from amber.core.contract.registries import DecisionKind
from amber.core.store import (
    AppendOnlyViolation,
    CompanyRepo,
    DecisionRepo,
    SchemaInvalid,
    ScopeGuard,
    Store,
)
from amber.core.store.repos.company_write import CompanyWriter
from tests.unit.store.conftest import T0

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.asyncio
async def test_merge_and_split_redirects_resolve_to_live_ids(store: Store) -> None:
    w, r = CompanyWriter(store), CompanyRepo(store)
    for cid in ("C-1", "C-2", "C-3", "C-4"):
        await w.mint(company_id=cid, legal_name=f"Acme {cid}", created_at=T0)
    await w.add_identifier(
        company_id="C-1",
        scheme="SOS",
        jurisdiction="US-TX",
        value="0801",
        source_id="tx",
        observed_at=T0,
    )
    with pytest.raises(SchemaInvalid):
        await w.add_identifier(
            company_id="C-2",
            scheme="SOS",
            jurisdiction="US-TX",
            value="0801",
            source_id="tx",
            observed_at=T0,
        )
    await w.redirect(
        old_company_id="C-2", new_company_ids=["C-1"], kind="merge", decision_id="D-1", at=T0
    )
    await w.redirect(
        old_company_id="C-1", new_company_ids=["C-3", "C-4"], kind="split", decision_id="D-2", at=T0
    )
    assert r.resolve_id("C-2") == ["C-3", "C-4"]
    assert r.resolve_id("C-3") == ["C-3"]
    assert r.by_identifier("SOS", "US-TX", "0801") == "C-1"
    with pytest.raises(SchemaInvalid):
        await w.redirect(
            old_company_id="C-3",
            new_company_ids=["C-1", "C-4"],
            kind="merge",
            decision_id=None,
            at=T0,
        )


@pytest.mark.asyncio
async def test_write_all_commits_company_writes_and_a_specialist_row_together(store: Store) -> None:
    """DOC3-vendor_discovery §P.12: a merge and the decision cursor commit in one transaction."""
    w, r = CompanyWriter(store), CompanyRepo(store)
    for cid in ("C-1", "C-2"):
        await w.mint(company_id=cid, legal_name=f"Acme {cid}", created_at=T0)
    marks: list[str] = []

    def cursor(conn: Connection) -> None:  # stands in for VdRepo's cursor-advance op
        marks.append("cursor")

    await w.write_all(
        w.redirect_op(
            old_company_id="C-2", new_company_ids=["C-1"], kind="merge", decision_id="D-1", at=T0
        ),
        w.add_alias_op(
            company_id="C-1", alias="Acme Two", alias_kind="merged", source_evidence_id=None
        ),
        cursor,
    )
    assert r.resolve_id("C-2") == ["C-1"]
    assert [a["alias"] for a in r.aliases("C-1")] == ["Acme Two"]
    assert marks == ["cursor"]


@pytest.mark.asyncio
async def test_write_all_rolls_back_every_op_when_one_fails(store: Store) -> None:
    w, r = CompanyWriter(store), CompanyRepo(store)
    for cid in ("C-1", "C-2", "C-3"):
        await w.mint(company_id=cid, legal_name=f"Acme {cid}", created_at=T0)

    def failing_cursor(conn: Connection) -> None:
        raise RuntimeError("cursor write failed")

    with pytest.raises(RuntimeError):
        await w.write_all(
            w.redirect_op(
                old_company_id="C-2",
                new_company_ids=["C-1"],
                kind="merge",
                decision_id="D-1",
                at=T0,
            ),
            w.mint_op(company_id="C-9", legal_name="Acme C-9", created_at=T0),
            failing_cursor,
        )
    assert r.resolve_id("C-2") == ["C-2"]
    assert r.get("C-9") is None

    with pytest.raises(SchemaInvalid):  # a bad redirect is refused when the op is built
        w.redirect_op(
            old_company_id="C-3",
            new_company_ids=["C-1", "C-2"],
            kind="merge",
            decision_id=None,
            at=T0,
        )


@pytest.mark.asyncio
async def test_human_decisions_are_append_only(store: Store) -> None:
    guard = ScopeGuard(frozenset({"S-OWNER"}), price_view=False)
    repo = DecisionRepo(store)
    d = HumanDecision(
        decision_id="HD-1",
        kind=DecisionKind.OPEN_ITEM_ANSWER,
        subject_ref="OI-1",
        subject_hash="h",
        decided_by="human:pm",
        decided_at=T0,
        decision={"answer": "yes"},
        reasons=["confirmed by phone"],
    )
    await repo.append(guard, "S-OWNER", d)
    assert repo.for_subject(guard, "OI-1") == [d]
    with pytest.raises(AppendOnlyViolation, match="append-only"):
        await store.write(
            lambda conn: conn.exec_driver_sql("UPDATE human_decision SET reasons='[]'")
        )
    with pytest.raises(AppendOnlyViolation, match="append-only"):
        await store.write(lambda conn: conn.exec_driver_sql("DELETE FROM human_decision"))


def _lint_with(tmp_path: Path, rel: str) -> subprocess.CompletedProcess[str]:
    src = tmp_path / "src"
    shutil.copytree(ROOT / "src", src, ignore=shutil.ignore_patterns("__pycache__"))
    planted = src / rel
    planted.write_text(
        "from amber.core.store.repos.company_write import CompanyWriter\n\n_ = CompanyWriter\n"
    )
    env = {**os.environ, "PYTHONPATH": str(src)}
    return subprocess.run(
        [
            str(Path(sys.executable).parent / "lint-imports"),
            "--config",
            str(ROOT / ".importlinter"),
            "--no-cache",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_company_write_import_outside_mint_and_redirects_is_flagged(tmp_path: Path) -> None:
    out = _lint_with(tmp_path, "amber/specialists/prequal/planted.py")
    assert out.returncode != 0, out.stdout
    assert (
        "only vendor_discovery mint and redirects import CompanyRepo write methods BROKEN"
        in out.stdout
    )


def test_company_write_import_from_mint_is_allowed(tmp_path: Path) -> None:
    out = _lint_with(tmp_path, "amber/specialists/vendor_discovery/mint.py")
    assert out.returncode == 0, out.stdout + out.stderr
