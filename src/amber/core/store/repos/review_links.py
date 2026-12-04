"""Coordinator-side review writes (DOC3-reviewer_challenger §P.3.6, RC-21, RC-6).

`Finding.dispute_state` and `reviewer_review_link.state` have exactly one writer: the
coordinator, through this repo (it satisfies `coordinator.reviewer_trigger.ReviewEffectsStore`).
`ReviewerRepo` only creates links with `state = 'open'`. A link is a flag unless its verdict is
`supported` (`NO_FLAG_VERDICT`): open no-challenge links never cap readiness (RC-15) and never
keep a dispute from settling.
"""

from __future__ import annotations

from typing import Literal, cast

from sqlalchemy import Connection, select, update

from amber.core.coordinator.reviewer_trigger import NO_FLAG_VERDICT, LinkRow, LinkState
from amber.core.store import schema as t
from amber.core.store.engine import Store
from amber.core.store.repos.results import FindingRepo
from amber.core.store.schema_reviewer import reviewer_review_link as link
from amber.core.store.scope import ScopeGuard

__all__ = ["ReviewLinkRepo"]


class ReviewLinkRepo:
    """Bound to one run's guard: every read and write is checked against its scopes."""

    def __init__(self, store: Store, guard: ScopeGuard) -> None:
        self._store = store
        self._guard = guard
        self._findings = FindingRepo(store)

    async def set_dispute_state(
        self, finding_id: str, state: Literal["none", "disputed", "resolved"]
    ) -> None:
        await self._findings.set_dispute_state(self._guard, finding_id, state)

    def open_links(self, target_finding_id: str) -> list[tuple[str, int]]:
        """The target's open flag links (verdict other than `supported`)."""
        q = select(link.c.review_finding_id, link.c.round_no, link.c.scope_id).where(
            link.c.target_finding_id == target_finding_id,
            link.c.state == "open",
            link.c.verdict != NO_FLAG_VERDICT,
        )
        with self._store.read() as conn:
            rows = conn.execute(q.order_by(link.c.round_no, link.c.review_finding_id)).all()
        out: list[tuple[str, int]] = []
        for r in rows:
            self._guard.check(r.scope_id)
            out.append((str(r.review_finding_id), int(r.round_no)))
        return out

    def link_state(self, review_finding_id: str, target_finding_id: str) -> LinkState | None:
        q = select(link.c.state, link.c.scope_id).where(
            link.c.review_finding_id == review_finding_id,
            link.c.target_finding_id == target_finding_id,
        )
        with self._store.read() as conn:
            row = conn.execute(q).one_or_none()
        if row is None:
            return None
        self._guard.check(row.scope_id)
        return cast(LinkState, row.state)

    def links(self, target_finding_id: str) -> list[LinkRow]:
        q = select(
            link.c.review_finding_id,
            link.c.round_no,
            link.c.state,
            link.c.correlation_id,
            link.c.target_output_hash,
            link.c.check_kind,
            link.c.target_subject_key,
            link.c.verdict,
            link.c.scope_id,
        ).where(link.c.target_finding_id == target_finding_id)
        with self._store.read() as conn:
            rows = conn.execute(q.order_by(link.c.round_no, link.c.review_finding_id)).all()
        out: list[LinkRow] = []
        for r in rows:
            self._guard.check(r.scope_id)
            out.append(
                LinkRow(
                    str(r.review_finding_id),
                    int(r.round_no),
                    cast(LinkState, r.state),
                    str(r.correlation_id),
                    str(r.target_output_hash),
                    str(r.check_kind),
                    str(r.target_subject_key),
                    str(r.verdict),
                )
            )
        return out

    async def dispute_if_open(self, review_finding_id: str, target_finding_id: str) -> bool:
        """RC-21 in one transaction: the link's state is read and `dispute_state='disputed'`
        written on the target only while the link is open (or the reviewer stored none)."""

        def op(conn: Connection) -> bool:
            row = conn.execute(
                select(link.c.state, link.c.scope_id).where(
                    link.c.review_finding_id == review_finding_id,
                    link.c.target_finding_id == target_finding_id,
                )
            ).one_or_none()
            if row is not None:
                self._guard.check(row.scope_id)
                if row.state != "open":
                    return False
            scope_id = conn.execute(
                select(t.finding.c.scope_id).where(t.finding.c.finding_id == target_finding_id)
            ).scalar_one_or_none()
            if scope_id is None:
                raise KeyError(target_finding_id)
            self._guard.check_write(scope_id)
            conn.execute(
                update(t.finding)
                .where(t.finding.c.finding_id == target_finding_id)
                .values(dispute_state="disputed")
            )
            return True

        return await self._store.write(op)

    async def settle_link(
        self, review_finding_id: str, target_finding_id: str, state: LinkState
    ) -> bool:
        """Move an open link to `state` and, if the target has no open flag link left (an open
        `supported` link does not count), write its `dispute_state='resolved'`, in one
        transaction (all or nothing)."""
        if state == "open":
            raise ValueError("a review link only moves out of 'open'")

        def op(conn: Connection) -> bool:
            if not self._move(conn, review_finding_id, target_finding_id, state):
                return False
            still_open = conn.execute(
                select(link.c.review_finding_id).where(
                    link.c.target_finding_id == target_finding_id,
                    link.c.state == "open",
                    link.c.verdict != NO_FLAG_VERDICT,
                )
            ).first()
            if still_open is None:
                scope_id = conn.execute(
                    select(t.finding.c.scope_id).where(t.finding.c.finding_id == target_finding_id)
                ).scalar_one_or_none()
                if scope_id is None:
                    raise KeyError(target_finding_id)
                self._guard.check_write(scope_id)
                conn.execute(
                    update(t.finding)
                    .where(t.finding.c.finding_id == target_finding_id)
                    .values(dispute_state="resolved")
                )
            return True

        return await self._store.write(op)

    def _move(
        self, conn: Connection, review_finding_id: str, target_finding_id: str, state: LinkState
    ) -> bool:
        scope_id = conn.execute(
            select(link.c.scope_id).where(
                link.c.review_finding_id == review_finding_id,
                link.c.target_finding_id == target_finding_id,
            )
        ).scalar_one_or_none()
        if scope_id is None:
            raise KeyError((review_finding_id, target_finding_id))
        self._guard.check_write(scope_id)
        done = conn.execute(
            update(link)
            .where(
                link.c.review_finding_id == review_finding_id,
                link.c.target_finding_id == target_finding_id,
                link.c.state == "open",
            )
            .values(state=state)
        )
        return done.rowcount > 0

    async def set_link_state(
        self, review_finding_id: str, target_finding_id: str, state: LinkState
    ) -> bool:
        """Move an `open` link to `state`. Returns False (nothing written) when the link has
        already left `open`; links never move back to `open` or between closed states."""
        if state == "open":
            raise ValueError("a review link only moves out of 'open'")

        def op(conn: Connection) -> bool:
            scope_id = conn.execute(
                select(link.c.scope_id).where(
                    link.c.review_finding_id == review_finding_id,
                    link.c.target_finding_id == target_finding_id,
                )
            ).scalar_one_or_none()
            if scope_id is None:
                raise KeyError((review_finding_id, target_finding_id))
            self._guard.check_write(scope_id)
            done = conn.execute(
                update(link)
                .where(
                    link.c.review_finding_id == review_finding_id,
                    link.c.target_finding_id == target_finding_id,
                    link.c.state == "open",
                )
                .values(state=state)
            )
            return done.rowcount > 0

        return await self._store.write(op)
