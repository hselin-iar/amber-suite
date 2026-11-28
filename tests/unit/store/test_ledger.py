"""Ledger resume and idempotency (DOC3-overall §3.5; DOC4 A3 done-when)."""

from __future__ import annotations

from pathlib import Path

import pytest

from amber.core.contract.registries import ErrorCode
from amber.core.store import (
    AlreadyDone,
    Claimed,
    InFlight,
    Ledger,
    SchemaInvalid,
    StepKey,
    Store,
    open_store,
    sqlite_url,
)


def key(step: str, fingerprint: str = "fp-1", request_id: str = "REQ-1") -> StepKey:
    return StepKey(request_id, "bid_leveling", step, fingerprint)


@pytest.mark.asyncio
async def test_ledger_resume_skips_done_and_reclaims_interrupted(tmp_path: Path) -> None:
    url = sqlite_url(tmp_path / "amber.db")
    first = await open_store(url)
    ledger = Ledger(first)
    assert await ledger.claim(key("intake")) == Claimed(key("intake").idempotency_key, 1)
    await ledger.complete(key("intake"), output_ref="R-INTAKE")
    assert isinstance(await ledger.claim(key("level")), Claimed)
    # Crash: the process dies with `level` still running; the store is simply abandoned.
    await first.stop()
    first.close()

    second = await open_store(url)  # startup sweep runs here
    try:
        resumed = Ledger(second)
        assert resumed.status(key("level")) == "interrupted"
        assert await resumed.claim(key("intake")) == AlreadyDone(
            key("intake").idempotency_key, "R-INTAKE"
        )
        assert await resumed.claim(key("level")) == Claimed(key("level").idempotency_key, 2)
        await resumed.complete(key("level"), output_ref="R-LEVEL")
        assert await resumed.claim(key("level")) == AlreadyDone(
            key("level").idempotency_key, "R-LEVEL"
        )
    finally:
        await second.stop()
        second.close()


@pytest.mark.asyncio
async def test_request_id_reuse_with_different_input_is_schema_invalid(store: Store) -> None:
    ledger = Ledger(store)
    await ledger.claim(key("intake", "fp-1"))
    with pytest.raises(SchemaInvalid) as err:
        await ledger.claim(key("intake", "fp-OTHER"))
    assert err.value.code is ErrorCode.SCHEMA_INVALID
    assert "idempotency key reuse with different input" in str(err.value)


@pytest.mark.asyncio
async def test_failed_step_is_reclaimed_and_running_step_is_in_flight(store: Store) -> None:
    ledger = Ledger(store)
    k = key("intake")
    await ledger.claim(k)
    assert await ledger.claim(k) == InFlight(k.idempotency_key)
    await ledger.fail(k, "MODEL_UNAVAILABLE")
    assert await ledger.claim(k) == Claimed(k.idempotency_key, 2)


@pytest.mark.asyncio
async def test_idempotency_key_depends_on_all_four_parts() -> None:
    base = key("intake")
    variants = [
        key("intake", "fp-2"),
        key("level"),
        key("intake", request_id="REQ-2"),
        StepKey("REQ-1", "compliance", "intake", "fp-1"),
    ]
    assert len({base.idempotency_key, *(v.idempotency_key for v in variants)}) == 5


@pytest.mark.asyncio
async def test_complete_without_claim_is_rejected(store: Store) -> None:
    with pytest.raises(SchemaInvalid):
        await Ledger(store).complete(key("never"), output_ref=None)
