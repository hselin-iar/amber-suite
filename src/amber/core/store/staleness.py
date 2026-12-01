"""Staleness graph: edges, BFS invalidation, early cutoff by output_hash (DOC3-overall §3.5; Bet C).

Protocol (the shell drives it; DOC2-overall §2.6 data flow step 6):
1. After a run, `record_edges(child, parents)` with what the agent actually read (tool-call
   log), each parent with the hash it had when read (document_version_hash or output_hash).
2. A new document version: `invalidate(old_ref, cause)` marks the out-edges of the parent and
   of every non-finding node under it invalidated, and every transitive dependant `stale`
   (BFS), one `finding.stale` each.
3. Lazy recompute of a stale finding, in dependency order: the shell first calls
   `record_edges` for the new read set, then `recomputed(finding_id, new_output_hash)`
   BEFORE saving the new finding row. If the hash is unchanged the recompute stops
   propagation (`finding.recomputed{early_cutoff: true}`): each stale dependant whose every
   in-edge is still valid (no invalidated edge, every finding parent fresh with the same hash it
   was read at) returns to `fresh` without recompute, transitively. A changed hash leaves the
   dependants stale for their own recompute.
4. `changes(since)` lists the freshness transitions, the "what changed" diff.
"""

from __future__ import annotations

import dataclasses
import hashlib
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import Connection, delete, insert, select, update

from amber.core.contract.events import FindingRecomputedPayload, FindingStalePayload, StaleCause
from amber.core.contract.finding import Finding
from amber.core.contract.ids import canonical_json
from amber.core.store import schema as t
from amber.core.store.engine import Store
from amber.core.store.errors import SchemaInvalid
from amber.core.store.repos.events import EventContext, RunEventRepo, append_event
from amber.core.store.scope import ScopeGuard

__all__ = [
    "FreshnessChange",
    "ParentRef",
    "RecomputeOutcome",
    "Ref",
    "Staleness",
    "output_hash",
]

FINDING = "finding"
_VOLATILE = frozenset({"freshness", "dispute_state", "check_status"})


def output_hash(finding: Finding) -> str:
    """sha256 of the finding's output, excluding fields the coordinator rewrites later."""
    body = finding.model_dump(mode="json", exclude=set(_VOLATILE))
    return hashlib.sha256(canonical_json(body).encode()).hexdigest()


@dataclass(frozen=True)
class Ref:
    id: str
    kind: str


@dataclass(frozen=True)
class ParentRef:
    id: str
    kind: str
    hash: str
    """The parent's version hash when the child read it."""


@dataclass(frozen=True)
class RecomputeOutcome:
    early_cutoff: bool
    revived: list[str]
    """Finding ids returned to fresh without recompute."""


@dataclass(frozen=True)
class FreshnessChange:
    finding_id: str
    freshness_from: Literal["fresh", "stale", "superseded"]
    freshness_to: Literal["fresh", "stale", "superseded"]
    at: datetime
    early_cutoff: bool


def _children(conn: Connection, parent_id: str) -> list[tuple[str, str]]:
    rows = conn.execute(
        select(t.edge.c.child_id, t.edge.c.child_kind)
        .where(t.edge.c.parent_id == parent_id)
        .order_by(t.edge.c.child_id)
    )
    return [(r.child_id, r.child_kind) for r in rows]


def _finding_state(conn: Connection, finding_id: str) -> tuple[str, str, str] | None:
    row = conn.execute(
        select(t.finding.c.freshness, t.finding.c.output_hash, t.finding.c.scope_id).where(
            t.finding.c.finding_id == finding_id
        )
    ).first()
    return None if row is None else (row.freshness, row.output_hash, row.scope_id)


def _set_freshness(conn: Connection, finding_id: str, freshness: str) -> None:
    conn.execute(
        update(t.finding).where(t.finding.c.finding_id == finding_id).values(freshness=freshness)
    )


class Staleness:
    def __init__(self, store: Store) -> None:
        self._store = store
        self._events = RunEventRepo(store)

    async def record_edges(self, child: Ref, parents: Sequence[ParentRef]) -> None:
        """Replace `child`'s in-edges with what it actually read."""
        if any(p.id == child.id for p in parents):
            raise SchemaInvalid(f"{child.id!r} cannot depend on itself")

        def op(conn: Connection) -> None:
            conn.execute(delete(t.edge).where(t.edge.c.child_id == child.id))
            unique = {p.id: p for p in parents}.values()
            if unique:
                conn.execute(
                    insert(t.edge),
                    [
                        {
                            "child_id": child.id,
                            "child_kind": child.kind,
                            "parent_id": p.id,
                            "parent_kind": p.kind,
                            "parent_hash": p.hash,
                            "invalidated_at": None,
                        }
                        for p in unique
                    ],
                )

        await self._store.write(op)

    async def invalidate(self, parent: Ref, cause: StaleCause, ev: EventContext) -> list[Ref]:
        """BFS over Edge from `parent`; every transitive dependant becomes stale."""

        def op(conn: Connection) -> list[Ref]:
            now = ev.clock.now()
            conn.execute(
                update(t.edge).where(t.edge.c.parent_id == parent.id).values(invalidated_at=now)
            )
            seen = {parent.id}
            path: dict[str, list[str]] = {parent.id: []}
            queue = deque([parent.id])
            stale: list[Ref] = []
            while queue:
                current = queue.popleft()
                for child_id, child_kind in _children(conn, current):
                    if child_id in seen:
                        continue
                    seen.add(child_id)
                    path[child_id] = [*path[current], current]
                    stale.append(Ref(child_id, child_kind))
                    queue.append(child_id)
                    if child_kind != FINDING:
                        # No freshness of its own: its readers must never be revived through it.
                        conn.execute(
                            update(t.edge)
                            .where(t.edge.c.parent_id == child_id)
                            .values(invalidated_at=now)
                        )
                        continue
                    state = _finding_state(conn, child_id)
                    if state is None or state[0] != "fresh":
                        continue
                    _set_freshness(conn, child_id, "stale")
                    payload = FindingStalePayload(
                        finding_id=child_id,
                        freshness_from="fresh",
                        freshness_to="stale",
                        cause=cause,
                        via=path[child_id],
                    )
                    pending = ev.event("finding.stale", payload.model_dump(mode="json"))
                    append_event(conn, dataclasses.replace(pending, scope_id=state[2]))
            return stale

        return await self._store.write(op)

    async def recomputed(
        self, finding_id: str, new_output_hash: str, ev: EventContext
    ) -> RecomputeOutcome:
        def op(conn: Connection) -> RecomputeOutcome:
            state = _finding_state(conn, finding_id)
            if state is None:
                raise SchemaInvalid(f"unknown finding {finding_id!r}")
            _, before, scope_id = state
            cutoff = before == new_output_hash
            conn.execute(
                update(t.finding)
                .where(t.finding.c.finding_id == finding_id)
                .values(freshness="fresh", output_hash=new_output_hash)
            )
            payload = FindingRecomputedPayload(
                finding_id=finding_id,
                output_hash_before=before,
                output_hash_after=new_output_hash,
                early_cutoff=cutoff,
            )
            pending = ev.event("finding.recomputed", payload.model_dump(mode="json"))
            append_event(conn, dataclasses.replace(pending, scope_id=scope_id))
            revived = _revive(conn, finding_id, new_output_hash, ev) if cutoff else []
            return RecomputeOutcome(early_cutoff=cutoff, revived=revived)

        return await self._store.write(op)

    def changes(self, guard: ScopeGuard, since: datetime) -> list[FreshnessChange]:
        """Freshness transitions after `since`, in event order."""
        out: list[FreshnessChange] = []
        for e in self._events.by_kind(guard, ["finding.stale", "finding.recomputed"], since=since):
            if e.kind == "finding.stale":
                p = FindingStalePayload.model_validate(e.payload)
                out.append(
                    FreshnessChange(
                        p.finding_id,
                        p.freshness_from,
                        p.freshness_to,
                        e.ts,
                        p.cause.kind == "early_cutoff",
                    )
                )
            else:
                r = FindingRecomputedPayload.model_validate(e.payload)
                out.append(FreshnessChange(r.finding_id, "stale", "fresh", e.ts, r.early_cutoff))
        return out


def _revivable(conn: Connection, child_id: str) -> bool:
    for e in conn.execute(select(t.edge).where(t.edge.c.child_id == child_id)):
        if e.invalidated_at is not None:
            return False
        if e.parent_kind == FINDING:
            state = _finding_state(conn, e.parent_id)
            if state is None or state[0] != "fresh" or state[1] != e.parent_hash:
                return False
    return True


def _revive(conn: Connection, root: str, root_hash: str, ev: EventContext) -> list[str]:
    revived: list[str] = []
    queue = deque([(root, [root])])
    while queue:
        current, via = queue.popleft()
        for child_id, child_kind in _children(conn, current):
            if child_kind != FINDING:
                continue
            state = _finding_state(conn, child_id)
            if state is None or state[0] != "stale" or not _revivable(conn, child_id):
                continue
            _set_freshness(conn, child_id, "fresh")
            revived.append(child_id)
            payload = FindingStalePayload(
                finding_id=child_id,
                freshness_from="stale",
                freshness_to="fresh",
                cause=StaleCause(kind="early_cutoff", ref=root, version_hash=root_hash),
                via=via,
            )
            pending = ev.event("finding.stale", payload.model_dump(mode="json"))
            append_event(conn, dataclasses.replace(pending, scope_id=state[2]))
            queue.append((child_id, [*via, child_id]))
    return revived
