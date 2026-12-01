"""Step ledger: resume skips completed steps (DOC3-overall §3.5; DOC1 F3).

idempotency_key = hash(request_id, specialist, step, input_fingerprint). One request runs a
given (specialist, step) with one input only: the same request_id with a different input
fingerprint is `SCHEMA_INVALID` ("idempotency key reuse with different input").

Step status: running -> done | failed; a crash leaves `running`, which the store's startup sweep
turns into `interrupted`. `claim` re-claims failed and interrupted steps (attempts + 1) and
returns `AlreadyDone(output_ref)` for a completed one.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Connection, insert, select, update

from amber.core.contract.ids import digest26
from amber.core.store import schema as t
from amber.core.store.engine import Store
from amber.core.store.errors import SchemaInvalid

__all__ = ["AlreadyDone", "Claimed", "InFlight", "Ledger", "StepKey"]


@dataclass(frozen=True)
class StepKey:
    request_id: str
    specialist: str
    step: str
    input_fingerprint: str

    @property
    def idempotency_key(self) -> str:
        return "STEP-" + digest26(
            [self.request_id, self.specialist, self.step, self.input_fingerprint]
        )


@dataclass(frozen=True)
class Claimed:
    idempotency_key: str
    attempt: int


@dataclass(frozen=True)
class AlreadyDone:
    idempotency_key: str
    output_ref: str | None


@dataclass(frozen=True)
class InFlight:
    """Another worker holds the step (status `running`); do not run it twice."""

    idempotency_key: str


class Ledger:
    def __init__(self, store: Store) -> None:
        self._store = store

    async def claim(self, key: StepKey) -> Claimed | AlreadyDone | InFlight:
        return await self._store.write(lambda conn: _claim(conn, key))

    async def complete(self, key: StepKey, output_ref: str | None) -> None:
        await self._store.write(
            lambda conn: _set(conn, key, status="done", output_ref=output_ref, error_class=None)
        )

    async def fail(self, key: StepKey, error_class: str) -> None:
        await self._store.write(
            lambda conn: _set(conn, key, status="failed", error_class=error_class)
        )

    def status(self, key: StepKey) -> str | None:
        with self._store.read() as conn:
            return conn.execute(
                select(t.step.c.status).where(t.step.c.idempotency_key == key.idempotency_key)
            ).scalar_one_or_none()


def _claim(conn: Connection, key: StepKey) -> Claimed | AlreadyDone | InFlight:
    row = conn.execute(
        select(t.step).where(
            t.step.c.request_id == key.request_id,
            t.step.c.specialist == key.specialist,
            t.step.c.step == key.step,
        )
    ).first()
    ikey = key.idempotency_key
    if row is None:
        conn.execute(
            insert(t.step).values(
                idempotency_key=ikey,
                request_id=key.request_id,
                specialist=key.specialist,
                step=key.step,
                status="running",
                attempts=1,
                input_fingerprint=key.input_fingerprint,
            )
        )
        return Claimed(ikey, 1)
    if row.input_fingerprint != key.input_fingerprint:
        raise SchemaInvalid("idempotency key reuse with different input")
    if row.status == "done":
        return AlreadyDone(ikey, row.output_ref)
    if row.status == "running":
        return InFlight(ikey)
    attempt = row.attempts + 1
    conn.execute(
        update(t.step)
        .where(t.step.c.idempotency_key == ikey)
        .values(status="running", attempts=attempt, error_class=None)
    )
    return Claimed(ikey, attempt)


def _set(conn: Connection, key: StepKey, **values: object) -> None:
    n = conn.execute(
        update(t.step).where(t.step.c.idempotency_key == key.idempotency_key).values(**values)
    ).rowcount
    if n != 1:
        raise SchemaInvalid(f"step {key.step!r} of request {key.request_id!r} was never claimed")
