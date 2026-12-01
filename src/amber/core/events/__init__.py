"""RunEvent emitter, TraceBlob gate, SSE fan-out, reducer, domain registry (DOC3-overall §3.9)."""

from amber.core.events.blobs import BlobAccessDenied, TraceBlobGate, can_read
from amber.core.events.domain import UnknownEventKind, check_kind, kind_for
from amber.core.events.emit import Emitter, EventHub, EventLog, MemoryEventLog, StoreEventLog
from amber.core.events.reducer import fold
from amber.core.events.sse import stream

__all__ = [
    "BlobAccessDenied",
    "Emitter",
    "EventHub",
    "EventLog",
    "MemoryEventLog",
    "StoreEventLog",
    "TraceBlobGate",
    "UnknownEventKind",
    "can_read",
    "check_kind",
    "fold",
    "kind_for",
    "stream",
]
