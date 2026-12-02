"""ReviewerRepo on SQLite WAL: round trips, scope isolation, no coordinator-only writes."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from amber.core.contract.envelope import Access
from amber.core.store import ScopeGuard, ScopeViolation, Store, migrate, sqlite_url
from amber.core.store import schema_reviewer as core_tables
from amber.specialists.reviewer import repo as repo_module
from amber.specialists.reviewer.repo import (
    CheckerResultRow,
    ReviewerRepo,
    ReviewLinkRow,
    ReviewTrialRow,
    Rubric,
    SpotCheckRow,
)

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


class _Clock:
    def now(self) -> datetime:
        return NOW

    def today(self) -> date:
        return NOW.date()


def _link(rid: str = "F-R1", target: str = "F-T1", **kw: Any) -> ReviewLinkRow:
    base: dict[str, Any] = {
        "review_finding_id": rid,
        "target_finding_id": target,
        "result_id": "R-1",
        "target_subject_key": "item:GEN-1",
        "target_output_hash": "h1",
        "check_kind": "source_support",
        "verdict": "supported",
        "rubric_version": "rc-0.3",
        "heterogeneity": "different_family",
        "round_no": 1,
        "correlation_id": "C-1",
        "cache_key": "ck-1",
    }
    return ReviewLinkRow(**{**base, **kw})


def _trial(rid: str = "F-R1", n: int = 1, order: str = "ab") -> ReviewTrialRow:
    return ReviewTrialRow(
        review_finding_id=rid,
        trial_no=n,
        order=order,
        result_id="R-1",
        model_alias="reviewer",
        model_id="m-1",
        provider="p",
        family="fam",
        prompt_version="v1",
        span_order_seed="seed-7",
        statement_answers={"s1": "TRUE"},
        verdict="supported",
        evidence_ids=["EV-1"],
        tokens_in=10,
        tokens_out=5,
        duration_ms=20,
    )


def _check(rid: str = "F-R1", idx: int = 0) -> CheckerResultRow:
    return CheckerResultRow(
        review_finding_id=rid,
        claim_sentence_idx=idx,
        result_id="R-1",
        checker_id="chk",
        checker_version="1",
        weights_sha256="w",
        family="f",
        claim_sentence_hash="c",
        span_hash="s",
        chunk_count=2,
        label="supported",
        raw_score=0.9,
        duration_ms=3,
    )


def _spot(sid: str, **kw: Any) -> SpotCheckRow:
    base: dict[str, Any] = {
        "spot_check_id": sid,
        "result_id": "R-1",
        "finding_id": "F-R1",
        "package_id": "PKG-1",
        "sampled_at": NOW,
        "seed": hashlib.sha256(b"PKG-1").hexdigest(),
        "sample_rule": "RC-8a",
    }
    return SpotCheckRow(**{**base, **kw})


def _run(tmp_path: Path, body: Callable[[Store], Awaitable[None]]) -> None:
    url = sqlite_url(tmp_path / "rv.db")
    migrate(url)

    async def _go() -> None:
        store = Store(url)
        await store.start()
        try:
            await body(store)
        finally:
            await store.stop()

    asyncio.run(_go())


def _repo(store: Store, scopes: list[str]) -> ReviewerRepo:
    return ReviewerRepo(
        store, _Clock(), ScopeGuard.for_run(scopes, Access(roles=["estimator"], price_view=False))
    )


def test_round_trip_cache_chain_and_wal(tmp_path: Path) -> None:
    async def body(store: Store) -> None:
        repo = _repo(store, ["S1"])
        assert repo.get_cached_review("ck-1", scope_id="S1") is None
        await repo.save_review(
            [_link(), _link(target="F-T2")],
            [_trial(), _trial(n=2, order="ba")],
            [_check(), _check(idx=1)],
            scope_id="S1",
        )
        cached = repo.get_cached_review("ck-1", scope_id="S1")
        assert cached is not None
        assert cached.review_finding_ids == ["F-R1"]
        assert [(lk.target_finding_id, lk.state) for lk in cached.links] == [
            ("F-T1", "open"),
            ("F-T2", "open"),
        ]
        assert [(t.trial_no, t.order) for t in cached.trials] == [(1, "ab"), (2, "ba")]
        assert cached.trials[0].statement_answers == {"s1": "TRUE"}
        assert [c.claim_sentence_idx for c in cached.checks] == [0, 1]
        assert cached.checks[0].raw_score == 0.9

        assert [
            lk.review_finding_id for lk in repo.open_links_for_target("F-T1", scope_id="S1")
        ] == ["F-R1"]
        await repo.save_review([_link("F-R2", round_no=2, cache_key="ck-2")], [], [], scope_id="S1")
        chain = repo.round_chain("item:GEN-1", scope_id="S1")
        assert [lk.round_no for lk in chain][-1] == 2
        assert len(chain) == 3
        with store.read() as conn:
            assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"

    _run(tmp_path, body)


def test_save_review_is_one_transaction(tmp_path: Path) -> None:
    async def body(store: Store) -> None:
        repo = _repo(store, ["S1"])
        with pytest.raises(Exception, match=r"UNIQUE|constraint"):
            await repo.save_review([_link()], [_trial(), _trial()], [], scope_id="S1")
        assert repo.round_chain("item:GEN-1", scope_id="S1") == []

    _run(tmp_path, body)


def test_scope_isolation(tmp_path: Path) -> None:
    async def body(store: Store) -> None:
        both = _repo(store, ["S1", "S2"])
        await both.save_review([_link()], [_trial()], [_check()], scope_id="S1")
        only2 = _repo(store, ["S2"])
        with pytest.raises(ScopeViolation):
            only2.get_cached_review("ck-1", scope_id="S1")
        with pytest.raises(ScopeViolation):
            only2.open_links_for_target("F-T1", scope_id="S1")
        with pytest.raises(ScopeViolation):
            only2.round_chain("item:GEN-1", scope_id="S1")
        with pytest.raises(ScopeViolation):
            await only2.save_review([_link("F-R9")], [], [], scope_id="S1")
        with pytest.raises(ScopeViolation):
            await only2.save_spot_check(_spot("SP-1"), scope_id="S1")
        with pytest.raises(ScopeViolation):
            only2.spot_check_stats("PKG-1", scope_id="S1")
        # a legal scope never sees the other scope's rows
        assert only2.get_cached_review("ck-1", scope_id="S2") is None
        assert only2.round_chain("item:GEN-1", scope_id="S2") == []
        with pytest.raises(ScopeViolation):
            await ReviewerRepo(store, _Clock(), ScopeGuard.system_scan()).save_review(
                [], [], [], scope_id="S1"
            )

    _run(tmp_path, body)


def test_spot_check_and_stats(tmp_path: Path) -> None:
    async def body(store: Store) -> None:
        repo = _repo(store, ["S1"])
        for i in range(3):
            await repo.save_spot_check(_spot(f"SP-{i}"), scope_id="S1")
        stats = repo.spot_check_stats("PKG-1", scope_id="S1")
        assert (stats.n_sampled, stats.n_answered, stats.disagree_share) == (3, 0, None)

        # the coordinator answers (simulated with raw SQL): stats count only answered rows
        def answer(conn: Any) -> None:
            conn.execute(
                text("UPDATE reviewer_spot_check SET answer='disagree' WHERE spot_check_id='SP-0'")
            )
            conn.execute(
                text("UPDATE reviewer_spot_check SET answer='agree' WHERE spot_check_id='SP-1'")
            )

        await store.write(answer)
        stats = repo.spot_check_stats("PKG-1", scope_id="S1")
        assert (stats.n_answered, stats.n_disagree, stats.disagree_share) == (2, 1, 0.5)
        assert repo.spot_check_stats("PKG-X", scope_id="S1").n_sampled == 0

    _run(tmp_path, body)


def test_rubric_idempotent_and_frozen(tmp_path: Path) -> None:
    async def body(store: Store) -> None:
        repo = _repo(store, ["S1"])
        rubric = Rubric(
            rubric_version="rc-0.3",
            items=[{"id": "R-SS-1"}],
            worked_examples=[],
            owner="sohan",
            frozen_at=NOW,
            sha256="abc",
        )
        await repo.register_rubric(rubric)
        await repo.register_rubric(rubric)
        assert repo.get_rubric_sha256("rc-0.3") == "abc"
        with pytest.raises(ValueError, match="frozen"):
            await repo.register_rubric(rubric.model_copy(update={"sha256": "zzz"}))
        assert repo.get_rubric_sha256("rc-0.3") == "abc"

    _run(tmp_path, body)


def test_repo_has_no_coordinator_writes(tmp_path: Path) -> None:
    public = {n for n, _ in inspect.getmembers(ReviewerRepo, inspect.isfunction) if n[0] != "_"}
    assert public == {
        "register_rubric",
        "get_rubric_sha256",
        "get_cached_review",
        "save_review",
        "open_links_for_target",
        "round_chain",
        "save_spot_check",
        "spot_check_stats",
    }
    src = inspect.getsource(repo_module).split('"""', 2)[2]
    for banned in ("update(", ".update(", "delete(", "dispute_state", "freshness", "UPDATE "):
        assert banned not in src.replace("model_copy(update", ""), banned

    async def body(store: Store) -> None:
        repo = _repo(store, ["S1"])
        for state in ("resolved_by_human", "cleared_by_rerun", "superseded"):
            with pytest.raises(ValueError, match="open"):
                await repo.save_review([_link(state=state)], [], [], scope_id="S1")
        with pytest.raises(ValueError, match="open"):
            await repo.save_review([_link(decision_ref="D-1")], [], [], scope_id="S1")
        with pytest.raises(ValueError, match="coordinator"):
            await repo.save_spot_check(_spot("SP-1", answer="agree"), scope_id="S1")
        await repo.save_review([_link()], [], [], scope_id="S1")
        (row,) = repo.round_chain("item:GEN-1", scope_id="S1")
        assert row.state == "open"
        assert row.decision_ref is None
        # re-saving the same review never changes an existing state
        with pytest.raises(IntegrityError):
            await repo.save_review([_link(verdict="not_supported")], [], [], scope_id="S1")
        with store.read() as conn:
            rows = conn.execute(text("SELECT state, verdict FROM reviewer_review_link")).all()
        assert [tuple(r) for r in rows] == [("open", "supported")]

    _run(tmp_path, body)


def test_code_lane_link_and_string_seeds_round_trip(tmp_path: Path) -> None:
    """Code-lane links carry no heterogeneity (§P.2.4); seeds are strings (contract)."""

    async def body(store: Store) -> None:
        repo = _repo(store, ["S1"])
        trial = _trial().model_copy(update={"span_order_seed": None})
        await repo.save_review([_link(heterogeneity=None)], [trial], [], scope_id="S1")
        (row,) = repo.round_chain("item:GEN-1", scope_id="S1")
        assert row.heterogeneity is None
        spot = _spot("SP-1")
        await repo.save_spot_check(spot, scope_id="S1")
        with store.read() as conn:
            seed = conn.execute(text("SELECT seed FROM reviewer_spot_check")).scalar()
            span = conn.execute(text("SELECT span_order_seed FROM reviewer_review_trial")).scalar()
        assert seed == spot.seed
        assert span is None

    _run(tmp_path, body)


def test_local_tables_match_core_schema() -> None:
    for local in repo_module.REPO_TABLES:
        core = core_tables.reviewer_review_link.metadata.tables[local.name]
        assert [(c.name, c.nullable, str(c.type)) for c in local.columns] == [
            (c.name, c.nullable, str(c.type)) for c in core.columns
        ], local.name
        assert [c.name for c in local.primary_key.columns] == [
            c.name for c in core.primary_key.columns
        ]
