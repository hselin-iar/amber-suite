"""ScopeGuard: every scoped read checks the row's scope; price data needs `access.price_view`.

DOC3-overall §3.5 and DOC2-overall §2.6 "Sensitive data":
- A read of a row whose `scope_id` is not one of the run's scopes raises `ScopeViolation`
  (`SCOPE_VIOLATION`, blocked).
- `price` data (evidence quotes and trace blobs with data_class "price", and the finding fields
  named by `PRICE_FIELDS`, CR-DOC3-bid_leveling-01) is redacted unless `price_view` is true.
  A finding that cites price evidence but whose type has no `PriceFieldSpec` fails closed: all
  its values and its payload are redacted.
- `vendor_confidential` data is readable only inside its own scope, which the scope check gives.

Repositories never take a caller-supplied scope id on its own: they take a `ScopeGuard`, built
by the coordinator from the run's `scope_ids` and `Access` (`for_run`). `system_scan()` is the
audit guard of DOC3-private_deployment §P.13 step 10: every scope, prices visible, used only
in-process by the canary scan, whose content never leaves the function.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, cast

from amber.core.contract.base import PRICE_FIELDS
from amber.core.contract.envelope import Access
from amber.core.contract.evidence import Evidence
from amber.core.contract.finding import Finding
from amber.core.contract.registries import DataClass
from amber.core.store.errors import ScopeViolation

__all__ = ["REDACTED", "ScopeGuard", "price_quote_types"]

REDACTED = "[REDACTED:price]"


def price_quote_types() -> frozenset[str]:
    """Finding types whose cited evidence quotes are price text."""
    return frozenset(t for t, spec in PRICE_FIELDS.items() if spec.evidence_quotes)


@dataclass(frozen=True)
class ScopeGuard:
    scope_ids: frozenset[str]
    price_view: bool
    system: bool = False

    @classmethod
    def for_run(cls, scope_ids: Iterable[str], access: Access) -> ScopeGuard:
        return cls(scope_ids=frozenset(scope_ids), price_view=access.price_view)

    @classmethod
    def system_scan(cls) -> ScopeGuard:
        """Audit-only guard over every scope (private_deployment `scan_canaries`)."""
        return cls(scope_ids=frozenset(), price_view=True, system=True)

    def narrow(self, scope_ids: Iterable[str]) -> ScopeGuard:
        """A unit's guard (§3.6 plan_core): narrowing only."""
        wanted = frozenset(scope_ids)
        if not self.system and not wanted <= self.scope_ids:
            raise ScopeViolation(f"cannot widen scopes to {sorted(wanted - self.scope_ids)}")
        return ScopeGuard(scope_ids=wanted, price_view=self.price_view, system=False)

    # --- checks ------------------------------------------------------------------------------

    def allows(self, scope_id: str) -> bool:
        return self.system or scope_id in self.scope_ids

    def check(self, scope_id: str) -> None:
        if not self.allows(scope_id):
            raise ScopeViolation(f"cross-scope read of scope {scope_id!r} blocked")

    def check_write(self, scope_id: str) -> None:
        """Writes land only in one of the run's scopes; the audit guard never writes."""
        if self.system or scope_id not in self.scope_ids:
            raise ScopeViolation(f"write to scope {scope_id!r} outside the run's scopes")

    def can_see(self, data_class: str | None) -> bool:
        return data_class != DataClass.PRICE.value or self.price_view

    # --- redaction ---------------------------------------------------------------------------

    def evidence(self, ev: Evidence, *, price_quote: bool = False) -> Evidence:
        """Strip a price quote: data_class "price", or cited by a finding type whose spec says
        its evidence quotes are prices (`PriceFieldSpec.evidence_quotes`)."""
        if self.price_view or (not price_quote and self.can_see(ev.data_class)):
            return ev
        return ev.model_copy(
            update={
                "quote": REDACTED,
                "normalized": None,
                "claim_supported": None,
                "verifier_log": None,
            }
        )

    def finding(self, f: Finding, *, cites_price: bool) -> Finding:
        """Strip the price fields of `f` for a viewer without `price_view`.

        `cites_price`: the finding or one of its values cites price evidence. Without a
        `PriceFieldSpec` such a finding fails closed: statement, values and payload all go.
        """
        if self.price_view:
            return f
        spec = PRICE_FIELDS.get(f.type)
        if spec is None and not cites_price:
            return f
        values = [
            v.model_copy(update={"value": None, "status": "missing"})
            if spec is None or v.field in spec.value_fields
            else v
            for v in f.values
        ]
        payload: dict[str, Any] = (
            {} if spec is None else _redact_paths(f.payload, spec.payload_fields)
        )
        update: dict[str, Any] = {"values": values, "payload": payload}
        if spec is None:
            update["statement"] = REDACTED
        return f.model_copy(update=update)


def _redact_paths(payload: Mapping[str, Any], paths: Iterable[str]) -> dict[str, Any]:
    out: dict[str, Any] = _deep_copy(payload)
    for path in paths:
        parts = path.split(".")
        node: Any = out
        for part in parts[:-1]:
            node = cast(dict[str, Any], node).get(part) if isinstance(node, dict) else None
            if node is None:
                break
        if isinstance(node, dict) and parts[-1] in node:
            cast(dict[str, Any], node)[parts[-1]] = REDACTED
    return out


def _deep_copy(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: _deep_copy(v) for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, list):
        return [_deep_copy(v) for v in value]  # pyright: ignore[reportUnknownVariableType]
    return value
