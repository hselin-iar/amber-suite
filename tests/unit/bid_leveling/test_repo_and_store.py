"""Unit tests for BidLevelingRepo (SQLite WAL), ScopeGuard, peer_line_stats, and isolation."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract.envelope import Access
from amber.core.store import ScopeGuard, ScopeViolation, Store, migrate, sqlite_url
from amber.specialists.bid_leveling.agreement import sample_k3
from amber.specialists.bid_leveling.isolation import find_canary_leaks
from amber.specialists.bid_leveling.models import (
    BaselineLineRec,
    BidderBundle,
    BidLineRec,
    LeveledRangeRec,
)
from amber.specialists.bid_leveling.repo import (
    BidLevelingRepo,
    PeerStats,
    ScopeBaselineRec,
    SuppressedPeerStats,
)


class _FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 11, 20, 12, 0, tzinfo=UTC)

    def today(self) -> date:
        return date(2026, 11, 20)


def test_repo_wal_scope_canary_redaction_and_peer_line_stats(tmp_path: Path) -> None:
    db_path = tmp_path / "bl.db"
    url = sqlite_url(db_path)
    migrate(url)

    async def _run() -> None:
        store = Store(url)
        await store.start()
        try:
            repo = BidLevelingRepo(store, _FixedClock())
            pkg_guard = ScopeGuard.for_run(
                ["SCOPE-PKG", "SCOPE-B1", "SCOPE-B2", "SCOPE-B3"],
                Access(roles=["estimator"], price_view=True),
            )
            baseline = ScopeBaselineRec(
                baseline_id="BL-SYN-001",
                package_id="PKG-1",
                scope_id="SCOPE-PKG",
                result_id="R-BL-1",
                version=1,
                currency_status="current",
                lines=(
                    BaselineLineRec(
                        line_id="BLN-001",
                        baseline_id="BL-SYN-001",
                        text="Supply 2000kW diesel generator",
                        spec_ref="26 32 13",
                    ),
                ),
                doc_hashes={"DOC-SPEC": "sha256:abc"},
                addenda_applied=(1,),
            )
            await repo.save_baseline(baseline, scope_id="SCOPE-PKG", guard=pkg_guard)
            loaded_bl = repo.get_baseline("BL-SYN-001", scope_id="SCOPE-PKG", guard=pkg_guard)
            assert loaded_bl is not None
            assert loaded_bl.lines[0].line_id == "BLN-001"

            def _make_bundle(bidder_id: str, scope_id: str, amt: Decimal) -> BidderBundle:
                return BidderBundle(
                    bidder_id=bidder_id,
                    scope_id=scope_id,
                    company_id=f"CMP-{bidder_id}",
                    bid_date=date(2026, 11, 15),
                    currency="USD",
                    bid_lines=(
                        BidLineRec(
                            bid_line_id=f"LN-{bidder_id}",
                            bidder_id=bidder_id,
                            kind="price_line",
                            amount=amt,
                            currency="USD",
                            baseline_line_id="BLN-001",
                            evidence_ids=(f"E-{bidder_id}",),
                        ),
                    ),
                    leveled_range=LeveledRangeRec(
                        bidder_id=bidder_id,
                        base=amt,
                        stated_sum=Decimal("0"),
                        est_low=Decimal("0"),
                        est_high=Decimal("0"),
                        unpriced_count=0,
                        low=amt,
                        high=amt,
                        open=False,
                        computation_id=f"cmp-{bidder_id}",
                    ),
                )

            # Persist 2 bidders -> peer_line_stats(exclude="BID-X") has n=2 < 3 -> suppressed
            await repo.save_bundle(
                _make_bundle("BID-1", "SCOPE-B1", Decimal("100000")),
                package_id="PKG-1",
                result_id="R-LVL-1",
                guard=pkg_guard,
            )
            await repo.save_bundle(
                _make_bundle("BID-2", "SCOPE-B2", Decimal("120000")),
                package_id="PKG-1",
                result_id="R-LVL-1",
                guard=pkg_guard,
            )

            suppressed = repo.peer_line_stats(
                "BLN-001",
                "BID-X",
                package_scope_id="SCOPE-PKG",
                guard=pkg_guard,
                result_id="R-LVL-1",
            )
            assert isinstance(suppressed, SuppressedPeerStats)
            assert suppressed.n == 2
            assert suppressed.reason == "n<3"

            # Add 3rd bidder -> peer_line_stats(exclude="BID-X") has n=3 -> typed PeerStats
            await repo.save_bundle(
                _make_bundle("BID-3", "SCOPE-B3", Decimal("144000")),
                package_id="PKG-1",
                result_id="R-LVL-1",
                guard=pkg_guard,
            )
            stats = repo.peer_line_stats(
                "BLN-001",
                "BID-X",
                package_scope_id="SCOPE-PKG",
                guard=pkg_guard,
                result_id="R-LVL-1",
            )
            assert isinstance(stats, PeerStats)
            assert stats.n == 3
            assert stats.median == Decimal("120000.0000")
            assert stats.min_amount == Decimal("100000.0000")
            assert stats.max_amount == Decimal("144000.0000")

            # Price-view gating on peer_line_stats & load_bundle
            no_pv_guard = ScopeGuard.for_run(
                ["SCOPE-PKG", "SCOPE-B1"],
                Access(roles=["viewer"], price_view=False),
            )
            pv_denied = repo.peer_line_stats(
                "BLN-001",
                "BID-X",
                package_scope_id="SCOPE-PKG",
                guard=no_pv_guard,
                result_id="R-LVL-1",
            )
            assert isinstance(pv_denied, SuppressedPeerStats)
            assert pv_denied.reason == "PRICE_VIEW_REQUIRED"

            redacted = repo.load_bundle(
                "BID-1",
                result_id="R-LVL-1",
                scope_id="SCOPE-B1",
                guard=no_pv_guard,
            )
            assert redacted is not None
            assert redacted["bid_lines"][0]["amount"] == "[REDACTED:price]"
            assert redacted["leveled_range"]["low"] == "[REDACTED:price]"

            # Scope isolation canary: B1 guard reading B2 scope raises ScopeViolation
            b1_guard = ScopeGuard.for_run(
                ["SCOPE-PKG", "SCOPE-B1"],
                Access(roles=["estimator"], price_view=True),
            )
            with pytest.raises(ScopeViolation):
                repo.load_bundle("BID-2", result_id="R-LVL-1", scope_id="SCOPE-B2", guard=b1_guard)
        finally:
            await store.stop()
            store.close()

    asyncio.run(_run())


def test_canary_leak_scanner_and_k3_agreement() -> None:
    leaks = find_canary_leaks(
        bidder_targets={"BID-A": ["Clarify alternator rating"], "BID-B": ["Quoted by AlphaPower"]},
        canary_tokens_by_bidder={"BID-A": ["AlphaPower", "198765"]},
    )
    assert leaks == [("BID-B", "BID-A", "AlphaPower")]

    calls: list[Any] = ["X-OFL", "X-OFL", "X-ACC"]

    async def _sampler(idx: int) -> str:
        return str(calls[idx])

    res = asyncio.run(sample_k3(_sampler, key_fn=lambda x: x))
    assert res.value == "X-OFL"
    assert res.votes == 2
    assert res.passed is True
