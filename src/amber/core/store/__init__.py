"""Tables, repositories, ledger and staleness (DOC3-overall §3.5).

`open_store(url)` is the session factory: it migrates the database to head, runs the startup
sweep and starts the single writer. Company write methods are deliberately not exported here
(`repos/company_write.py`; import-linter contract `company-write-access`).
"""

from amber.core.store.adapters import (
    StoreBlobStore,
    StoreDocumentRepoPort,
    StoreSnapshotRegistrySource,
)
from amber.core.store.engine import Store, WriteOp, sqlite_url
from amber.core.store.errors import AppendOnlyViolation, SchemaInvalid, ScopeViolation, StoreError
from amber.core.store.ledger import AlreadyDone, Claimed, InFlight, Ledger, StepKey
from amber.core.store.migrate import upgrade as migrate
from amber.core.store.repos import (
    CompanyRecord,
    CompanyRepo,
    DecisionRepo,
    DocumentRecord,
    DocumentRepo,
    EgressLogRepo,
    EgressRow,
    EventContext,
    EvidenceRepo,
    EvidenceRowRecord,
    EvidenceRowRepo,
    FetchReceiptRepo,
    FindingRepo,
    OpenItemRepo,
    PendingEvent,
    ProductRecord,
    ProductRepo,
    ResultRepo,
    RunEventRepo,
    SnapshotRecord,
    SnapshotRepo,
    TraceBlobRepo,
    redact_envelope,
)
from amber.core.store.scope import REDACTED, ScopeGuard
from amber.core.store.staleness import (
    FreshnessChange,
    ParentRef,
    RecomputeOutcome,
    Ref,
    Staleness,
    output_hash,
)

__all__ = [
    "REDACTED",
    "AlreadyDone",
    "AppendOnlyViolation",
    "Claimed",
    "CompanyRecord",
    "CompanyRepo",
    "DecisionRepo",
    "DocumentRecord",
    "DocumentRepo",
    "EgressLogRepo",
    "EgressRow",
    "EventContext",
    "EvidenceRepo",
    "EvidenceRowRecord",
    "EvidenceRowRepo",
    "FetchReceiptRepo",
    "FindingRepo",
    "FreshnessChange",
    "InFlight",
    "Ledger",
    "OpenItemRepo",
    "ParentRef",
    "PendingEvent",
    "ProductRecord",
    "ProductRepo",
    "RecomputeOutcome",
    "Ref",
    "ResultRepo",
    "RunEventRepo",
    "SchemaInvalid",
    "ScopeGuard",
    "ScopeViolation",
    "SnapshotRecord",
    "SnapshotRepo",
    "Staleness",
    "StepKey",
    "Store",
    "StoreBlobStore",
    "StoreDocumentRepoPort",
    "StoreError",
    "StoreSnapshotRegistrySource",
    "TraceBlobRepo",
    "WriteOp",
    "migrate",
    "open_store",
    "output_hash",
    "redact_envelope",
    "sqlite_url",
]


async def open_store(url: str, *, migrate_to_head: bool = True) -> Store:
    """Migrate (by default), then start the store's writer on the running loop."""
    if migrate_to_head:
        migrate(url)
    store = Store(url)
    await store.start()
    return store
