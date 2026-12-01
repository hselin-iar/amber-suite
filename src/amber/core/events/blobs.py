"""TraceBlob put/get with the data_class gate (DOC3-overall §3.9; CR-bid_leveling-01).

Prompts and completions are stored as TraceBlobs in the run's scope, never inline in events. A
`price` blob is readable only with `access.price_view`; every read is also scope-checked. The
store-backed `TraceBlobRepo` enforces the same rule through its `ScopeGuard`; `TraceBlobGate`
applies it to any `BlobStore` (the in-memory one included) so the two cannot drift.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from amber.core.contract.envelope import Access
from amber.core.contract.events import TraceBlobRef
from amber.core.contract.registries import DataClass
from amber.core.ports import BlobStore

__all__ = ["BlobAccessDenied", "TraceBlobGate", "can_read"]


class BlobAccessDenied(PermissionError):
    """The reader may not see this blob (price without price_view, or another scope)."""


def can_read(data_class: str, access: Access) -> bool:
    return data_class != DataClass.PRICE or access.price_view


@dataclass
class TraceBlobGate:
    """A `BlobStore` behind the data_class gate, for one reader's access and scopes."""

    store: BlobStore
    access: Access
    scope_ids: frozenset[str]
    _index: dict[str, tuple[str, str]] = field(default_factory=lambda: {})
    """ref -> (scope_id, data_class) of blobs written through this gate."""

    def put(self, data: bytes, *, scope_id: str, data_class: DataClass) -> TraceBlobRef:
        if scope_id not in self.scope_ids:
            raise BlobAccessDenied(f"cannot write a blob into scope {scope_id!r}")
        ref = self.store.put(data, scope_id=scope_id, data_class=data_class)
        self._index[ref.ref] = (scope_id, str(data_class))
        return ref

    def get(self, ref: TraceBlobRef) -> bytes:
        """Read a blob. Its scope and data_class come from what the gate wrote, or from the store
        (`describe(ref) -> (scope_id, data_class)`); never from the caller. A ref neither knows
        is refused."""
        known = self._index.get(ref.ref)
        if known is None:
            describe = getattr(self.store, "describe", None)
            if describe is None:
                raise BlobAccessDenied(f"blob {ref.ref!r} is unknown to this gate")
            scope, data_class = describe(ref.ref)
            known = (str(scope), str(data_class))
        scope_id, data_class = known
        if scope_id not in self.scope_ids:
            raise BlobAccessDenied(f"blob {ref.ref!r} is outside the reader's scopes")
        if not can_read(data_class, self.access):
            raise BlobAccessDenied(f"blob {ref.ref!r} is price data; access.price_view required")
        return self.store.get(ref.ref)
