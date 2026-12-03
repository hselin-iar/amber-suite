"""Coordinator-side review writes (DOC3-reviewer_challenger §P.3.6, RC-21, RC-6).

`Finding.dispute_state` and `reviewer_review_link.state` have exactly one writer: the
coordinator, through this repo (it satisfies `coordinator.reviewer_trigger.ReviewEffectsStore`).
`ReviewerRepo` only creates links with `state = 'open'`.
"""

from __future__ import annotations

from typing import Literal, cast

from sqlalchemy import Connection, select, update

from amber.core.store.engine import Store
from amber.core.store.repos.results import FindingRepo
from amber.core.store.schema_reviewer import reviewer_review_link as link
from amber.core.store.scope import ScopeGuard

__all__ = ["ReviewLinkRepo"]

LinkState = Literal["open", "resolved_by_human", "cleared_by_rerun", "superseded"]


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
        q = select(link.c.review_finding_id, link.c.round_no, link.c.scope_id).where(
            link.c.target_finding_id == target_finding_id, link.c.state == "open"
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
