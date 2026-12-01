"""check_freshness / list_dependents / changes(since) for tools and the UI (DOC3-overall §3.8).

Thin, read-only views over the store's staleness graph (`core/store/staleness.py`, A3), for the
shared MCP tools `check_freshness(result_id)` / `list_dependents(result_id)` and the HTTP
`changes?since=` route. Those callers need a store-backed coordinator and are not built in A8.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select

from amber.core.store import schema as t
from amber.core.store.engine import Store
from amber.core.store.repos import FindingRepo
from amber.core.store.scope import ScopeGuard
from amber.core.store.staleness import Staleness

__all__ = ["Freshness", "FreshnessView"]


@dataclass(frozen=True)
class FreshnessView:
    result_id: str
    fresh: bool
    stale_finding_ids: list[str]


class Freshness:
    def __init__(self, store: Store) -> None:
        self._store = store
        self._findings = FindingRepo(store)
        self._staleness = Staleness(store)

    def check_freshness(self, guard: ScopeGuard, result_id: str) -> FreshnessView:
        findings = self._findings.for_result(guard, result_id)
        stale = set(self._findings.stale(guard))
        ids = [f.finding_id for f in findings if f.finding_id in stale]
        return FreshnessView(result_id, not ids, ids)

    def list_dependents(self, guard: ScopeGuard, result_id: str) -> list[str]:
        """Finding ids whose edges point at any finding of this result (direct dependents)."""
        own = [f.finding_id for f in self._findings.for_result(guard, result_id)]
        if not own:
            return []
        q = select(t.edge.c.child_id).where(t.edge.c.parent_id.in_(own))
        with self._store.read() as conn:
            children = sorted({str(r[0]) for r in conn.execute(q)})
        return [c for c in children if c not in own]

    def changes(self, guard: ScopeGuard, since: datetime) -> list[dict[str, Any]]:
        return [
            {
                "finding_id": c.finding_id,
                "from": c.freshness_from,
                "to": c.freshness_to,
                "at": c.at.isoformat(),
            }
            for c in self._staleness.changes(guard, since)
        ]
