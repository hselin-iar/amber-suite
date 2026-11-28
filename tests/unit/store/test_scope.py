"""Scope canary and cross-scope reads (DOC3-overall §3.5 Testing; DOC4 A3 done-when).

A price string is planted in a bidder's scope (evidence quote, finding value and payload,
trace blob, run event payload ref). It must never reach another scope's outputs or traces, and
a reader in the same scope without `price_view` must not see it either.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from amber.core.contract.base import PriceFieldSpec, register_price_fields
from amber.core.contract.envelope import Access
from amber.core.contract.finding import Value
from amber.core.contract.registries import DataClass, ErrorCode
from amber.core.store import (
    REDACTED,
    EvidenceRepo,
    FindingRepo,
    OpenItemRepo,
    ResultRepo,
    RunEventRepo,
    ScopeGuard,
    ScopeViolation,
    Store,
    TraceBlobRepo,
)
from amber.core.store import schema as t
from tests.unit.store.conftest import clock, event_ctx, make_envelope, make_evidence, make_finding

CANARY = "USD 4,817,203.17-CANARY-7F3A"
BIDDER = "S-BIDDER-A"
OTHER = "S-BIDDER-B"

register_price_fields(PriceFieldSpec(finding_type="test.price_screen", evidence_quotes=True))
register_price_fields(
    PriceFieldSpec(
        finding_type="test.leveled_range",
        value_fields=("leveled_low_amount",),
        payload_fields=("low_amount", "detail.pairs"),
        evidence_quotes=True,
    )
)

PRICED = ScopeGuard.for_run({BIDDER}, Access(roles=["estimator"], price_view=True))
UNPRICED = ScopeGuard.for_run({BIDDER}, Access(roles=["engineer"], price_view=False))
OTHER_RUN = ScopeGuard.for_run({OTHER}, Access(roles=["estimator"], price_view=True))


async def _plant(store: Store) -> dict[str, str]:
    ev_price = make_evidence(CANARY, data_class=DataClass.PRICE)
    ev_plain = make_evidence("Delivery 14 weeks ARO", document_id="DOC-2")
    leveled = make_finding(
        "test.leveled_range",
        "line-1",
        [ev_price],
        values=[
            Value(field="leveled_low_amount", value=CANARY, status="ok"),
            Value(field="line_count", value=12, status="ok"),
        ],
        payload={"low_amount": CANARY, "detail": {"pairs": [CANARY]}, "currency": "USD"},
    )
    # A finding type with no PriceFieldSpec that cites price evidence fails closed.
    untyped = make_finding(
        "test.unregistered",
        "line-2",
        [ev_price],
        values=[Value(field="note", value=CANARY, status="ok")],
        payload={"echo": CANARY},
    )
    plain = make_finding("test.delivery", "line-3", [ev_plain], payload={"weeks": 14})
    env = make_envelope([leveled, untyped, plain], [ev_price, ev_plain])
    await ResultRepo(store).save(PRICED, BIDDER, env)
    blobs = TraceBlobRepo(store, clock())
    ref = await blobs.put(
        PRICED, f"prompt: level {CANARY}".encode(), scope_id=BIDDER, data_class=DataClass.PRICE
    )
    await RunEventRepo(store).append(
        PRICED,
        event_ctx(BIDDER).event(
            "domain.bid_leveling.test_tick", {"step": "level", "blob_ref": ref.ref}
        ),
    )
    return {
        "result": env.result_id,
        "leveled": leveled.finding_id,
        "untyped": untyped.finding_id,
        "plain": plain.finding_id,
        "ev_price": ev_price.evidence_id,
        "blob": ref.ref,
    }


@pytest.mark.asyncio
async def test_cross_scope_reads_raise_scope_violation(store: Store) -> None:
    ids = await _plant(store)
    reads = [
        lambda: ResultRepo(store).get(OTHER_RUN, ids["result"]),
        lambda: FindingRepo(store).get(OTHER_RUN, ids["leveled"]),
        lambda: FindingRepo(store).for_result(OTHER_RUN, ids["result"]),
        lambda: EvidenceRepo(store).get(OTHER_RUN, ids["ev_price"]),
        lambda: EvidenceRepo(store).for_document(OTHER_RUN, "DOC-1"),
        lambda: TraceBlobRepo(store, clock()).get(OTHER_RUN, ids["blob"]),
        lambda: TraceBlobRepo(store, clock()).refs(OTHER_RUN, BIDDER),
    ]
    for read in reads:
        with pytest.raises(ScopeViolation) as err:
            read()
        assert err.value.code is ErrorCode.SCOPE_VIOLATION
    # Scoped listings never cross either: the other run sees nothing of the bidder's.
    assert RunEventRepo(store).list(OTHER_RUN, "RUN-1") == []
    assert OpenItemRepo(store).open_items(OTHER_RUN) == []
    assert FindingRepo(store).stale(OTHER_RUN) == []


@pytest.mark.asyncio
async def test_writes_outside_the_runs_scopes_are_refused(store: Store) -> None:
    env = make_envelope([], [])
    with pytest.raises(ScopeViolation):
        await ResultRepo(store).save(OTHER_RUN, BIDDER, env)
    with pytest.raises(ScopeViolation):
        await ResultRepo(store).save(ScopeGuard.system_scan(), BIDDER, env)
    with pytest.raises(ScopeViolation):
        PRICED.narrow({BIDDER, OTHER})


@pytest.mark.asyncio
async def test_scope_canary_never_reaches_other_scopes_or_unpriced_viewers(store: Store) -> None:
    ids = await _plant(store)

    # Another scope's run produces its own outputs and traces (and fails to read the bidder's).
    other_env = make_envelope([make_finding("test.delivery", "other-line")], [], request_id="REQ-2")
    await ResultRepo(store).save(OTHER_RUN, OTHER, other_env)
    await TraceBlobRepo(store, clock()).put(
        OTHER_RUN, b"prompt: delivery only", scope_id=OTHER, data_class=DataClass.INTERNAL
    )
    with pytest.raises(ScopeViolation):
        ResultRepo(store).get(OTHER_RUN, ids["result"])

    # Audit scan (system guard, in-process): every artefact outside the bidder's scope.
    with store.read() as conn:
        foreign = [
            *conn.execute(select(t.result.c.envelope).where(t.result.c.scope_id != BIDDER)),
            *conn.execute(select(t.finding).where(t.finding.c.scope_id != BIDDER)),
            *conn.execute(select(t.evidence).where(t.evidence.c.scope_id != BIDDER)),
            *conn.execute(select(t.run_event).where(t.run_event.c.scope_id != BIDDER)),
        ]
        foreign_blobs = list(
            conn.execute(select(t.trace_blob.c.content).where(t.trace_blob.c.scope_id != BIDDER))
        )
    assert foreign
    assert foreign_blobs
    assert CANARY not in json.dumps([list(r) for r in foreign], default=str)
    assert all(CANARY.encode() not in bytes(r.content) for r in foreign_blobs)

    # Same scope, no price_view: every read path is redacted.
    outputs = [
        ResultRepo(store).get(UNPRICED, ids["result"]).model_dump_json(),
        *(f.model_dump_json() for f in FindingRepo(store).for_result(UNPRICED, ids["result"])),
        FindingRepo(store).get(UNPRICED, ids["leveled"]).model_dump_json(),
        EvidenceRepo(store).get(UNPRICED, ids["ev_price"]).model_dump_json(),
        *(e.model_dump_json() for e in RunEventRepo(store).list(UNPRICED, "RUN-1")),
    ]
    assert [out for out in outputs if CANARY in out] == []
    with pytest.raises(ScopeViolation):
        TraceBlobRepo(store, clock()).get(UNPRICED, ids["blob"])

    leveled = FindingRepo(store).get(UNPRICED, ids["leveled"])
    assert leveled.values[0].value is None
    assert leveled.values[0].status == "missing"
    assert leveled.values[1].value == 12  # not a price field
    assert leveled.payload == {
        "low_amount": REDACTED,
        "detail": {"pairs": REDACTED},
        "currency": "USD",
    }
    untyped = FindingRepo(store).get(UNPRICED, ids["untyped"])
    assert untyped.payload == {}
    assert untyped.values[0].value is None
    plain = FindingRepo(store).get(UNPRICED, ids["plain"])
    assert plain.payload == {"weeks": 14}

    # With the grant, the same scope sees the price (the canary really is in the store).
    assert CANARY in FindingRepo(store).get(PRICED, ids["leveled"]).model_dump_json()
    assert CANARY.encode() in TraceBlobRepo(store, clock()).get(PRICED, ids["blob"])
    assert CANARY.encode() in TraceBlobRepo(store, clock()).get(
        ScopeGuard.system_scan(), ids["blob"]
    )


@pytest.mark.asyncio
async def test_same_bytes_as_price_get_their_own_gated_blob(store: Store) -> None:
    blobs = TraceBlobRepo(store, clock())
    data = f"completion: {CANARY}".encode()
    internal = await blobs.put(PRICED, data, scope_id=BIDDER, data_class=DataClass.INTERNAL)
    priced = await blobs.put(PRICED, data, scope_id=BIDDER, data_class=DataClass.PRICE)
    assert internal.ref != priced.ref
    with pytest.raises(ScopeViolation):
        blobs.get(UNPRICED, priced.ref)


@pytest.mark.asyncio
async def test_untagged_quotes_of_a_price_quote_type_and_value_level_price_citations(
    store: Store,
) -> None:
    ev_untagged = make_evidence(f"Line 4 {CANARY}", document_id="DOC-9")
    ev_price = make_evidence(CANARY, data_class=DataClass.PRICE, document_id="DOC-8")
    ev_plain = make_evidence("Delivery 14 weeks ARO", document_id="DOC-7")
    screen = make_finding("test.price_screen", "line-4", [ev_untagged])
    via_value = make_finding(
        "test.unregistered",
        "line-5",
        [ev_plain],
        values=[Value(field="note", value=1, status="ok", evidence_ids=[ev_price.evidence_id])],
        statement=f"bid is {CANARY}",
    )
    env = make_envelope([screen, via_value], [ev_untagged, ev_price, ev_plain])
    await ResultRepo(store).save(PRICED, BIDDER, env)

    assert EvidenceRepo(store).get(UNPRICED, ev_untagged.evidence_id).quote == REDACTED
    assert all(e.quote == REDACTED for e in EvidenceRepo(store).for_document(UNPRICED, "DOC-9"))
    assert FindingRepo(store).get(UNPRICED, via_value.finding_id).statement == REDACTED
    assert CANARY not in ResultRepo(store).get(UNPRICED, env.result_id).model_dump_json()
    assert EvidenceRepo(store).get(PRICED, ev_untagged.evidence_id).quote == f"Line 4 {CANARY}"
