"""Staleness suite (DOC3-overall §3.5 Testing; DOC4 A3 done-when; Bet C).

Graph (edges = what each child actually read):

    DS-1 (datasheet) ── F_a ── F_b ── F_c
          └──────────────────── F_d ─┘ (F_d reads DS-1 directly AND F_a)
    DS-2 ── F_x ── F_y                  (unrelated)
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from amber.core.contract.events import FindingRecomputedPayload, StaleCause
from amber.core.store import (
    FindingRepo,
    ParentRef,
    Ref,
    ResultRepo,
    RunEventRepo,
    SchemaInvalid,
    ScopeGuard,
    Staleness,
    Store,
)
from amber.core.store.staleness import output_hash
from tests.unit.store.conftest import clock, event_ctx, make_envelope, make_evidence, make_finding

GUARD = ScopeGuard(frozenset({"S-OWNER"}), price_view=True)
CAUSE = StaleCause(kind="document", ref="DS-1", version_hash="vh-DS-1-rev2")


async def _graph(store: Store) -> dict[str, str]:
    ev1 = make_evidence("rated 480 V", document_id="DS-1")
    ev2 = make_evidence("weight 900 kg", document_id="DS-2")
    fs = {
        "a": make_finding("t.a", "a", [ev1]),
        "b": make_finding("t.b", "b"),
        "c": make_finding("t.c", "c"),
        "d": make_finding("t.d", "d", [ev1]),
        "x": make_finding("t.x", "x", [ev2]),
        "y": make_finding("t.y", "y"),
    }
    await ResultRepo(store).save(GUARD, "S-OWNER", make_envelope(list(fs.values()), [ev1, ev2]))
    ids = {k: f.finding_id for k, f in fs.items()}
    h = {k: output_hash(f) for k, f in fs.items()}
    st = Staleness(store)

    def fin(k: str) -> ParentRef:
        return ParentRef(ids[k], "finding", h[k])

    doc1, doc2 = ParentRef("DS-1", "document", "vh-DS-1"), ParentRef("DS-2", "document", "vh-DS-2")
    await st.record_edges(Ref(ids["a"], "finding"), [doc1])
    await st.record_edges(Ref(ids["b"], "finding"), [fin("a")])
    await st.record_edges(Ref(ids["c"], "finding"), [fin("b"), fin("d")])
    await st.record_edges(Ref(ids["d"], "finding"), [doc1, fin("a")])
    await st.record_edges(Ref(ids["x"], "finding"), [doc2])
    await st.record_edges(Ref(ids["y"], "finding"), [fin("x")])
    return ids


def _fresh(store: Store, ids: dict[str, str]) -> dict[str, str]:
    repo = FindingRepo(store)
    return {k: repo.get(GUARD, fid).freshness for k, fid in ids.items()}


@pytest.mark.asyncio
async def test_datasheet_revision_invalidates_exactly_its_dependants(store: Store) -> None:
    ids = await _graph(store)
    stale = await Staleness(store).invalidate(Ref("DS-1", "document"), CAUSE, event_ctx())

    assert {r.id for r in stale} == {ids["a"], ids["b"], ids["c"], ids["d"]}
    assert _fresh(store, ids) == {
        "a": "stale", "b": "stale", "c": "stale", "d": "stale", "x": "fresh", "y": "fresh"
    }  # fmt: skip
    events = RunEventRepo(store).list(GUARD, "RUN-1")
    assert [e.kind for e in events] == ["finding.stale"] * 4
    assert {e.payload["finding_id"] for e in events} == set(stale_ids := {r.id for r in stale})
    assert all(e.payload["cause"]["ref"] == "DS-1" for e in events)
    by_id = {e.payload["finding_id"]: e.payload["via"] for e in events}
    assert by_id[ids["b"]] == ["DS-1", ids["a"]]
    assert len(stale_ids) == 4


@pytest.mark.asyncio
async def test_identical_recompute_stops_propagation_with_early_cutoff(store: Store) -> None:
    ids = await _graph(store)
    st = Staleness(store)
    ev = event_ctx()
    await st.invalidate(Ref("DS-1", "document"), CAUSE, ev)

    # The shell recomputes F_a against revision 2; its output is byte-identical.
    before = FindingRepo(store).get(GUARD, ids["a"])
    await st.record_edges(Ref(ids["a"], "finding"), [ParentRef("DS-1r2", "document", "vh-r2")])
    outcome = await st.recomputed(ids["a"], output_hash(before), ev)

    assert outcome.early_cutoff is True
    # F_b and F_c come back without recompute; F_d read the old datasheet itself, so it stays
    # stale, and F_c (which also reads F_d) is revived only once F_d is fresh again.
    assert outcome.revived == [ids["b"]]
    assert _fresh(store, ids) == {
        "a": "fresh", "b": "fresh", "c": "stale", "d": "stale", "x": "fresh", "y": "fresh"
    }  # fmt: skip

    recomputed = [
        e for e in RunEventRepo(store).list(GUARD, "RUN-1") if e.kind == "finding.recomputed"
    ]
    assert len(recomputed) == 1
    payload = FindingRecomputedPayload.model_validate(recomputed[0].payload)
    assert payload.early_cutoff is True
    assert payload.output_hash_before == payload.output_hash_after

    # F_d recomputes identically too: now F_c's every parent is fresh at the hash it read.
    d = FindingRepo(store).get(GUARD, ids["d"])
    await st.record_edges(
        Ref(ids["d"], "finding"),
        [
            ParentRef("DS-1r2", "document", "vh-r2"),
            ParentRef(ids["a"], "finding", output_hash(before)),
        ],
    )
    outcome_d = await st.recomputed(ids["d"], output_hash(d), ev)
    assert outcome_d.revived == [ids["c"]]
    assert set(_fresh(store, ids).values()) == {"fresh"}


@pytest.mark.asyncio
async def test_changed_output_keeps_dependants_stale(store: Store) -> None:
    ids = await _graph(store)
    st = Staleness(store)
    ev = event_ctx()
    await st.invalidate(Ref("DS-1", "document"), CAUSE, ev)
    await st.record_edges(Ref(ids["a"], "finding"), [ParentRef("DS-1r2", "document", "vh-r2")])

    outcome = await st.recomputed(ids["a"], "a-different-output-hash", ev)

    assert outcome.early_cutoff is False
    assert outcome.revived == []
    fresh = _fresh(store, ids)
    assert fresh["a"] == "fresh"
    assert (fresh["b"], fresh["c"], fresh["d"]) == ("stale", "stale", "stale")


@pytest.mark.asyncio
async def test_changes_since_lists_freshness_transitions(store: Store) -> None:
    ids = await _graph(store)
    c = clock()
    ev = event_ctx(c=c)
    st = Staleness(store)
    start = c.now() - timedelta(seconds=1)
    await st.invalidate(Ref("DS-1", "document"), CAUSE, ev)
    c.advance(timedelta(minutes=1))
    mid = c.now() - timedelta(seconds=1)
    a = FindingRepo(store).get(GUARD, ids["a"])
    await st.record_edges(Ref(ids["a"], "finding"), [ParentRef("DS-1r2", "document", "vh-r2")])
    await st.recomputed(ids["a"], output_hash(a), ev)

    all_changes = st.changes(GUARD, start)
    assert len(all_changes) == 4 + 1 + 1  # four stale, F_a recomputed, F_b revived
    later = st.changes(GUARD, mid)
    assert [(ch.finding_id, ch.freshness_to, ch.early_cutoff) for ch in later] == [
        (ids["a"], "fresh", True),
        (ids["b"], "fresh", True),
    ]


@pytest.mark.asyncio
async def test_a_finding_cannot_depend_on_itself(store: Store) -> None:
    with pytest.raises(SchemaInvalid):
        await Staleness(store).record_edges(
            Ref("F-1", "finding"), [ParentRef("F-1", "finding", "h")]
        )


@pytest.mark.asyncio
async def test_no_revival_through_a_non_finding_node_under_the_changed_document(
    store: Store,
) -> None:
    """DS-1 -> R (a result) -> F and DS-1 -> G -> F: F read R, which depends on DS-1."""
    ev1 = make_evidence("rated 480 V", document_id="DS-1")
    g, f = make_finding("t.g", "g", [ev1]), make_finding("t.f", "f")
    await ResultRepo(store).save(GUARD, "S-OWNER", make_envelope([g, f], [ev1]))
    st, ev = Staleness(store), event_ctx()
    doc = ParentRef("DS-1", "document", "vh-DS-1")
    await st.record_edges(Ref(g.finding_id, "finding"), [doc])
    await st.record_edges(Ref("R-UPSTREAM", "result"), [doc])
    await st.record_edges(
        Ref(f.finding_id, "finding"),
        [
            ParentRef("R-UPSTREAM", "result", "rh"),
            ParentRef(g.finding_id, "finding", output_hash(g)),
        ],
    )
    stale = await st.invalidate(Ref("DS-1", "document"), CAUSE, ev)
    assert {r.id for r in stale} == {g.finding_id, "R-UPSTREAM", f.finding_id}

    outcome = await st.recomputed(g.finding_id, output_hash(g), ev)
    assert outcome.early_cutoff is True
    assert outcome.revived == []
    assert FindingRepo(store).get(GUARD, f.finding_id).freshness == "stale"


@pytest.mark.asyncio
async def test_resaving_a_finding_keeps_coordinator_and_staleness_state(store: Store) -> None:
    ids = await _graph(store)
    st, ev, repo = Staleness(store), event_ctx(), FindingRepo(store)
    await repo.set_dispute_state(GUARD, ids["a"], "disputed")
    await st.invalidate(Ref("DS-1", "document"), CAUSE, ev)
    a = repo.get(GUARD, ids["a"])
    changed = a.model_copy(update={"statement": "rated 600 V", "dispute_state": "none"})
    # The shell saves the recomputed finding BEFORE calling recomputed(): still no false cutoff.
    await ResultRepo(store).save(GUARD, "S-OWNER", make_envelope([changed], [], request_id="REQ-2"))
    after = repo.get(GUARD, ids["a"])
    assert after.dispute_state == "disputed"
    assert after.freshness == "stale"
    outcome = await st.recomputed(ids["a"], output_hash(changed), ev)
    assert outcome.early_cutoff is False
    assert repo.get(GUARD, ids["b"]).freshness == "stale"
