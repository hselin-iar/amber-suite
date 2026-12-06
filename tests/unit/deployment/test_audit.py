"""Pure parts of `deployment.audit_run` (`audit.py`): chain gap ranking, the count joins and
the PD-8 window."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from amber.core.store.repos import EgressRow
from amber.deployment.audit import RunWindow, chain_gap, join_models, peak_per_minute
from amber.deployment.egress_types import ChainIssue, ChainReport

T0 = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def test_chain_gap_ranks_by_seq_then_kind() -> None:
    issues = (
        ChainIssue(3, "prev_hash_mismatch"),
        ChainIssue(2, "row_hash_mismatch"),
        ChainIssue(2, "mirror_mismatch"),
    )
    gap = chain_gap(ChainReport(0, 3, 3, issues))
    assert gap is not None
    assert (gap.kind, gap.first_bad_seq) == ("mirror_mismatch", 2)


def test_chain_gap_counts_rows_missing_from_the_end() -> None:
    gap = chain_gap(ChainReport(2, 5, 1))
    assert gap is not None
    assert (gap.kind, gap.first_bad_seq) == ("missing_seq", 4)
    assert chain_gap(ChainReport(2, 5, 3)) is None


def _window(rows: list[str], errors: list[str | None]) -> RunWindow:
    class Event:
        kind = "llm.call"
        run_id = "RUN-1"
        node_id = None

        def __init__(self, error: str | None) -> None:
            self.payload: dict[str, Any] = {"error_type": error}

    made = tuple(
        EgressRow(
            seq=i,
            prev_hash="p",
            row_hash="h",
            ts=T0,
            caller="reviewer_challenger",
            destination="llm:8080",
            decision=decision,
            run_id="RUN-1",
            call_kind="model",
        )
        for i, decision in enumerate(rows, start=1)
    )
    return RunWindow(
        run_ids=frozenset({"RUN-1"}),
        events=tuple(Event(e) for e in errors),  # type: ignore[arg-type]
        rows=made,
        unattributed_sockets=(),
        segment=made,
        history=(),
        first_seq=1,
        last_seq=len(made),
        first_ts=T0,
        last_ts=T0,
    )


@pytest.mark.parametrize(
    ("rows", "errors", "missing", "extra", "ambiguous", "matched"),
    [
        (["allow"], [None], 0, 0, 0, 1),
        ([], [None, None], 2, 0, 0, 0),
        (["allow", "allow"], [None], 0, 1, 0, 0),
        (["block"], ["EGRESS_DENIED"], 0, 0, 0, 0),
        (["allow"], [None, "SCHEMA_INVALID"], 0, 0, 1, 0),
        (["allow", "allow"], [None, "MODEL_UNAVAILABLE"], 0, 0, 0, 2),
    ],
)
def test_join_models(
    rows: list[str],
    errors: list[str | None],
    missing: int,
    extra: int,
    ambiguous: int,
    matched: int,
) -> None:
    found = join_models(_window(rows, errors))
    assert sum(n for _, n in found.missing) == missing
    assert sum(n for _, n, _ in found.extra) == extra
    assert len(found.ambiguous) == ambiguous
    assert found.matched == matched


def test_peak_per_minute_uses_a_sliding_60_s_window() -> None:
    stamps = [T0 + timedelta(seconds=s) for s in (0, 30, 59, 60, 200)]
    assert peak_per_minute(stamps) == 3
    assert peak_per_minute([]) == 0
