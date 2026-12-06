"""Store-backed adapters for `BlobStore`, `DocumentRepoPort` and `RegistrySource`."""

from __future__ import annotations

import builtins
import concurrent.futures
import csv
import hashlib
import json
import logging
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

from sqlalchemy import Connection, insert, select

from amber.core.contract.events import TraceBlobRef
from amber.core.contract.ids import digest26
from amber.core.contract.registries import DataClass
from amber.core.ingest.models import DocumentRecord
from amber.core.ports import Clock
from amber.core.store import schema as t
from amber.core.store.engine import Store
from amber.core.store.repos._rows import as_dict
from amber.core.store.repos.shared import SnapshotRepo

__all__ = [
    "StoreBlobStore",
    "StoreDocumentRepoPort",
    "StoreSnapshotRegistrySource",
]

_log = logging.getLogger(__name__)


def _persist(
    store: Store, op: Callable[[Connection], Any], on_done: Callable[[], None], *, what: str
) -> None:
    """Write `op`; `on_done` drops the in-memory pending copy whether the write landed or not, so
    a failed write is never served from memory. A queued failure is logged (its caller has
    returned); a synchronous one is raised."""
    if store.accepting():
        fut: concurrent.futures.Future[Any] = store.enqueue_nowait(op)

        def _cb(done: concurrent.futures.Future[Any]) -> None:
            on_done()
            exc = None if done.cancelled() else done.exception()
            if done.cancelled() or exc is not None:
                _log.error("store write of %s failed and was dropped: %r", what, exc)

        fut.add_done_callback(_cb)
    else:
        try:
            store.write_sync(op)
        finally:
            on_done()


class StoreBlobStore:
    """`BlobStore` persisted in SQLite `trace_blob` with synchronous `put`/`get`/`describe`."""

    def __init__(self, store: Store, clock: Clock) -> None:
        self._store = store
        self._clock = clock
        self._lock = threading.Lock()
        self._pending: dict[str, tuple[str, str, bytes]] = {}

    def put(self, data: bytes, *, scope_id: str, data_class: DataClass) -> TraceBlobRef:
        sha = hashlib.sha256(data).hexdigest()
        ref = TraceBlobRef(
            ref="TB-" + digest26([scope_id, sha, data_class.value]),
            sha256=sha,
            bytes=len(data),
            data_class=data_class,
        )
        values = {
            "ref": ref.ref,
            "scope_id": scope_id,
            "sha256": sha,
            "bytes": len(data),
            "data_class": data_class.value,
            "content": data,
            "created_at": self._clock.now(),
        }

        def op(conn: Connection) -> None:
            exists = conn.execute(select(t.trace_blob.c.ref).where(t.trace_blob.c.ref == ref.ref))
            if exists.first() is None:
                conn.execute(insert(t.trace_blob).values(**values))

        def clear() -> None:
            with self._lock:
                self._pending.pop(ref.ref, None)

        with self._lock:
            self._pending[ref.ref] = (scope_id, data_class.value, data)
        _persist(self._store, op, clear, what=f"trace blob {ref.ref}")
        return ref

    def describe(self, ref: str) -> tuple[str, str]:
        with self._lock:
            cached = self._pending.get(ref)
        if cached is not None:
            return cached[0], cached[1]
        with self._store.read() as conn:
            row = conn.execute(
                select(t.trace_blob.c.scope_id, t.trace_blob.c.data_class).where(
                    t.trace_blob.c.ref == ref
                )
            ).first()
        if row is None:
            raise KeyError(ref)
        return str(row.scope_id), str(row.data_class)

    def get(self, ref: str) -> bytes:
        with self._lock:
            cached = self._pending.get(ref)
        if cached is not None:
            return cached[2]
        with self._store.read() as conn:
            row = conn.execute(
                select(t.trace_blob.c.content, t.trace_blob.c.sha256).where(
                    t.trace_blob.c.ref == ref
                )
            ).first()
        if row is None:
            raise KeyError(ref)
        content = bytes(row.content)
        if hashlib.sha256(content).hexdigest() != str(row.sha256):
            raise ValueError(f"trace blob {ref} content does not match its stored sha256")
        return content


def _doc_from_row(data: Mapping[str, Any]) -> DocumentRecord:
    prov = data.get("provenance")
    return DocumentRecord(
        document_id=str(data["document_id"]),
        scope_id=str(data["scope_id"]),
        doc_type=str(data["doc_type"]),
        version=str(data["version"]) if data.get("version") is not None else None,
        document_version_hash=str(data["document_version_hash"]),
        path=str(data["path"]) if data.get("path") is not None else None,
        page_count=int(data["page_count"]) if data.get("page_count") is not None else None,
        provenance=cast(Mapping[str, Any], prov) if isinstance(prov, Mapping) else None,
    )


class StoreDocumentRepoPort:
    """Store-backed `DocumentRepoPort` over `t.document` (`core/ingest/repo.py`)."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._lock = threading.Lock()
        self._pending: dict[str, DocumentRecord] = {}

    def add(self, doc: DocumentRecord) -> None:
        existing = self.by_hash(doc.document_version_hash)
        try:
            by_id = self.get(doc.document_id)
        except KeyError:
            by_id = None
        if by_id is not None:
            if by_id == doc:
                return
            raise ValueError(f"document {doc.document_id!r} is already registered differently")
        if existing is not None and existing.document_id == doc.document_id:
            return

        values = {
            "document_id": doc.document_id,
            "scope_id": doc.scope_id,
            "doc_type": doc.doc_type,
            "version": doc.version,
            "document_version_hash": doc.document_version_hash,
            "path": doc.path,
            "page_count": doc.page_count,
            "provenance": dict(doc.provenance) if doc.provenance is not None else {},
        }

        def op(conn: Connection) -> None:
            found = conn.execute(
                select(t.document.c.document_id).where(t.document.c.document_id == doc.document_id)
            ).first()
            if found is None:
                conn.execute(insert(t.document).values(**values))

        def clear() -> None:
            with self._lock:
                self._pending.pop(doc.document_id, None)

        with self._lock:
            self._pending[doc.document_id] = doc
        _persist(self._store, op, clear, what=f"document {doc.document_id}")

    def get(self, document_id: str) -> DocumentRecord:
        with self._lock:
            cached = self._pending.get(document_id)
        if cached is not None:
            return cached
        with self._store.read() as conn:
            row = conn.execute(
                select(t.document).where(t.document.c.document_id == document_id)
            ).first()
        if row is None:
            raise KeyError(document_id)
        return _doc_from_row(as_dict(row))

    def by_hash(self, sha256: str) -> DocumentRecord | None:
        with self._lock:
            for doc in self._pending.values():
                if doc.document_version_hash == sha256:
                    return doc
        with self._store.read() as conn:
            row = conn.execute(
                select(t.document).where(t.document.c.document_version_hash == sha256)
            ).first()
        return None if row is None else _doc_from_row(as_dict(row))

    def list(self, scope_id: str) -> builtins.list[DocumentRecord]:
        with self._store.read() as conn:
            rows = [
                _doc_from_row(as_dict(r))
                for r in conn.execute(select(t.document).where(t.document.c.scope_id == scope_id))
            ]
        seen = {r.document_id for r in rows}
        with self._lock:
            for doc in self._pending.values():
                if doc.scope_id == scope_id and doc.document_id not in seen:
                    rows.append(doc)
        return rows


class StoreSnapshotRegistrySource:
    """Store-backed `RegistrySource` reading snapshot manifests & local snapshot files."""

    def __init__(
        self,
        store: Store,
        *,
        source_id: str,
        snapshots_dir: Path | None = None,
    ) -> None:
        self._snapshots = SnapshotRepo(store)
        self.source_id = source_id
        self._snapshots_dir = snapshots_dir

    async def query(self, query: Mapping[str, str]) -> list[Mapping[str, Any]]:
        """Rows of the snapshot named by `snapshot_id`, filtered by the other keys (casefolded).
        A snapshot that is missing, belongs to another source or has no readable records is a
        LookupError, never an empty list: an empty list means the snapshot holds no match."""
        snapshot_id = query.get("snapshot_id")
        if not snapshot_id:
            raise LookupError(f"{self.source_id}: query has no snapshot_id")
        snap = self._snapshots.get(snapshot_id)
        if snap is None:
            raise LookupError(f"{self.source_id}: snapshot {snapshot_id!r} is not registered")
        if snap.manifest.get("source_id") != self.source_id:
            raise LookupError(
                f"{self.source_id}: snapshot {snapshot_id!r} belongs to source "
                f"{snap.manifest.get('source_id')!r}"
            )
        records = self._load_records(snapshot_id, snap.manifest)
        filters = {k: v for k, v in query.items() if k != "snapshot_id"}
        if not filters:
            return records
        return [
            row
            for row in records
            if all(str(row.get(k, "")).casefold() == str(v).casefold() for k, v in filters.items())
        ]

    def _load_records(
        self, snapshot_id: str, manifest: Mapping[str, Any]
    ) -> list[Mapping[str, Any]]:
        for key in ("records", "rows"):
            inline = manifest.get(key)
            if isinstance(inline, list):
                return [
                    cast(Mapping[str, Any], item)
                    for item in cast(list[Any], inline)
                    if isinstance(item, Mapping)
                ]
        where = f"{self.source_id}: snapshot {snapshot_id!r}"
        rel = manifest.get("records_path") or manifest.get("path")
        if not isinstance(rel, str) or not rel:
            raise LookupError(f"{where} names no records")
        if self._snapshots_dir is None:
            raise LookupError(f"{where}: no snapshots directory is configured")
        base = self._snapshots_dir.resolve()
        candidate = (base / rel).resolve()
        if not candidate.is_relative_to(base):
            raise LookupError(f"{where}: records path is outside the snapshots directory")
        if not candidate.is_file():
            raise LookupError(f"{where}: records file {rel!r} is missing")
        if candidate.suffix == ".json":
            data: Any = json.loads(candidate.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise LookupError(f"{where}: records file {rel!r} is not a JSON list")
            return [
                cast(Mapping[str, Any], r) for r in cast(list[Any], data) if isinstance(r, Mapping)
            ]
        if candidate.suffix == ".csv":
            with candidate.open("r", encoding="utf-8", newline="") as fh:
                return [dict(r) for r in csv.DictReader(fh)]
        raise LookupError(f"{where}: records file {rel!r} is neither .json nor .csv")
