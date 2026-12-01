"""Per-bidder isolation monitor and DE-4 canary scanner (DOC3 §P.3.4, §P.5, BL-24)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from amber.core.specialist import RunContext
from amber.specialists.bid_leveling.events import emit_isolation_check
from amber.specialists.bid_leveling.models import RuleEffect
from amber.specialists.bid_leveling.rules.guards import check_bl24

__all__ = [
    "AccessRecord",
    "IsolationMonitor",
    "find_canary_leaks",
]


@dataclass(frozen=True)
class AccessRecord:
    tool_name: str
    ref_id: str
    scope_id: str


@dataclass
class IsolationMonitor:
    """Tracks every scope touched by each bidder unit and emits BL-24 audit checks."""

    package_scope_ids: frozenset[str] = frozenset()
    _records_by_bidder: dict[str, list[AccessRecord]] = field(
        default_factory=dict[str, list[AccessRecord]]
    )
    _allowed_by_bidder: dict[str, frozenset[str]] = field(default_factory=dict[str, frozenset[str]])

    def register_unit(self, bidder_id: str, *, bidder_scope_id: str) -> None:
        self._allowed_by_bidder[bidder_id] = frozenset({bidder_scope_id}) | self.package_scope_ids
        self._records_by_bidder.setdefault(bidder_id, [])

    def record_access(
        self,
        bidder_id: str,
        *,
        scope_id: str,
        ref_id: str,
        tool_name: str,
    ) -> None:
        self._records_by_bidder.setdefault(bidder_id, []).append(
            AccessRecord(tool_name=tool_name, ref_id=ref_id, scope_id=scope_id)
        )

    def scopes_read(self, bidder_id: str) -> list[str]:
        return sorted({r.scope_id for r in self._records_by_bidder.get(bidder_id, ())})

    def verify_unit(
        self,
        ctx: RunContext,
        bidder_id: str,
        *,
        step_id: str = "bidder",
        bidder_scope_id: str,
    ) -> RuleEffect:
        """Audit all accesses recorded for `bidder_id` and emit isolation event."""
        allowed = self._allowed_by_bidder.get(
            bidder_id, frozenset({bidder_scope_id}) | self.package_scope_ids
        )
        read_scopes = self.scopes_read(bidder_id)
        foreign = [s for s in read_scopes if s not in allowed]
        if foreign:
            # Feed check_bl24 a scope sequence that fails `!= expected_scope_id`.
            eff = check_bl24(bidder_scope_id, bidder_id, read_scopes, step_id=step_id)
        else:
            # Allowed scopes = bidder scope + package scopes -> clean pass under expected scope.
            eff = check_bl24(
                bidder_scope_id,
                bidder_id,
                [bidder_scope_id] if read_scopes else (),
                step_id=step_id,
            )
        violation = bool(foreign)
        emit_isolation_check(
            ctx,
            step_id=step_id,
            bidder_id=bidder_id,
            scope_ids_read=read_scopes,
            violation=violation,
        )
        return eff


def find_canary_leaks(
    *,
    bidder_targets: Mapping[str, Iterable[str]],
    canary_tokens_by_bidder: Mapping[str, Sequence[str]],
) -> list[tuple[str, str, str]]:
    """Return `(recipient_bidder_id, source_bidder_id, token)` for any cross-bidder canary leak."""
    leaks: list[tuple[str, str, str]] = []
    for recipient_id, texts in bidder_targets.items():
        combined = "\n".join(texts).casefold()
        for source_id, tokens in canary_tokens_by_bidder.items():
            if source_id == recipient_id:
                continue
            for tok in tokens:
                if tok and tok.casefold() in combined:
                    leaks.append((recipient_id, source_id, tok))
    return leaks
