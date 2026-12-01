"""Document repository port and content-addressed original store (DOC3-overall §3.3, §3.5).

`InMemoryDocumentRepo` holds the same `DocumentRecord` shape as the A3 SQL repository.
`OriginalStore` keeps original bytes on disk under their sha256, written read-only; `read`
re-checks the hash so a tampered original is never served.
"""

from __future__ import annotations

import builtins
import hashlib
import os
import re
import tempfile
from pathlib import Path
from typing import Final, Protocol

from amber.core.ingest.models import DocumentRecord

__all__ = ["DocumentRepoPort", "InMemoryDocumentRepo", "OriginalStore"]

_SHA256: Final = re.compile(r"[0-9a-f]{64}")


class DocumentRepoPort(Protocol):
    def add(self, doc: DocumentRecord) -> None: ...

    def get(self, document_id: str) -> DocumentRecord:
        """KeyError when absent."""
        ...

    def by_hash(self, sha256: str) -> DocumentRecord | None: ...

    def list(self, scope_id: str) -> builtins.list[DocumentRecord]: ...


class InMemoryDocumentRepo:
    def __init__(self) -> None:
        self._by_id: dict[str, DocumentRecord] = {}
        self._by_hash: dict[str, DocumentRecord] = {}

    def add(self, doc: DocumentRecord) -> None:
        existing = self._by_id.get(doc.document_id)
        if existing is not None and existing != doc:
            raise ValueError(f"document {doc.document_id!r} is already registered differently")
        self._by_id[doc.document_id] = doc
        self._by_hash.setdefault(doc.document_version_hash, doc)

    def get(self, document_id: str) -> DocumentRecord:
        return self._by_id[document_id]

    def by_hash(self, sha256: str) -> DocumentRecord | None:
        return self._by_hash.get(sha256)

    def list(self, scope_id: str) -> builtins.list[DocumentRecord]:
        return [doc for doc in self._by_id.values() if doc.scope_id == scope_id]


class OriginalStore:
    """Original bytes at `<root>/<sha[:2]>/<sha>`, mode 0o444, written atomically."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def _location(self, sha256: str) -> Path:
        if not _SHA256.fullmatch(sha256):
            raise ValueError(f"not a lowercase sha256 hex digest: {sha256!r}")
        return self._root / sha256[:2] / sha256

    def put(self, data: bytes) -> tuple[str, Path]:
        sha256 = hashlib.sha256(data).hexdigest()
        target = self._location(sha256)
        if target.exists():
            return sha256, target
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.chmod(tmp, 0o444)
            os.replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return sha256, target

    def path(self, sha256: str) -> Path:
        """Path of a stored original; KeyError when it was never stored."""
        target = self._location(sha256)
        if not target.is_file():
            raise KeyError(sha256)
        return target

    def read(self, sha256: str) -> bytes:
        data = self.path(sha256).read_bytes()
        if hashlib.sha256(data).hexdigest() != sha256:
            raise ValueError(f"original {sha256} hash mismatch: stored bytes were altered")
        return data
