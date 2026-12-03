from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import BinaryIO, Protocol, cast

import yaml
from pydantic import AwareDatetime, Field
from warcio.archiveiterator import ArchiveIterator  # pyright: ignore[reportMissingTypeStubs]

from amber.core.contract import StrictModel

from .receipts import content_hash
from .terms import Robots


@dataclass(frozen=True)
class SnapshotPage:
    page_id: str
    source_id: str
    url: str
    title: str
    text: str
    path: Path
    warc_record_id: str
    fetched_at: datetime
    content_hash: str
    robots: Robots
    archive_hash: str | None = None


class _RecordHeaders(Protocol):
    def get_header(self, name: str) -> str | None: ...


class _HttpHeaders(_RecordHeaders, Protocol):
    def get_statuscode(self) -> str: ...


class _ArchiveRecord(Protocol):
    rec_type: str
    rec_headers: _RecordHeaders
    http_headers: _HttpHeaders | None

    def content_stream(self) -> BinaryIO: ...


class _ManifestPage(StrictModel):
    page_id: str
    source_id: str
    url: str
    title: str
    text: str
    path: str
    archive_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    warc_record_id: str
    fetched_at: AwareDatetime
    content_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    robots: Robots


class _Manifest(StrictModel):
    pages: list[_ManifestPage]


def read_response(
    page: SnapshotPage, archive: bytes | None = None
) -> tuple[int, str | None, bytes] | None:
    with page.path.open("rb") if archive is None else BytesIO(archive) as stream:
        for record in cast("Iterable[_ArchiveRecord]", ArchiveIterator(stream)):
            if (
                record.rec_type == "response"
                and record.rec_headers.get_header("WARC-Record-ID") == page.warc_record_id
                and record.rec_headers.get_header("WARC-Target-URI") == page.url
            ):
                headers = record.http_headers
                if headers is None:
                    return None
                return (
                    int(headers.get_statuscode()),
                    headers.get_header("Content-Type"),
                    record.content_stream().read(),
                )
    return None


# Request-local index of the validated snapshot pages.
class SnapshotRepo:
    def __init__(self, pages: Iterable[SnapshotPage] = ()) -> None:
        self.pages = {page.page_id: page for page in pages}
        self._records = {page.warc_record_id: page for page in self.pages.values()}

    def read(self, record_id: str) -> bytes | None:
        page = self._records.get(record_id)
        if page is None:
            return None
        try:
            response = read_response(page)
        except OSError:
            return None
        return response[2] if response else None


def snapshot_from_manifest(manifest: object, root: Path) -> SnapshotRepo:
    """Validate repository paths and archive digests from a pinned manifest."""
    data = _Manifest.model_validate(manifest)
    root = root.resolve()
    pages: list[SnapshotPage] = []
    page_ids: set[str] = set()
    record_ids: set[str] = set()
    for row in data.pages:
        if row.page_id in page_ids or row.warc_record_id in record_ids:
            raise ValueError("Snapshot manifest contains duplicate page or archive record IDs")
        path = (root / row.path).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError(f"Snapshot archive is outside the data root or missing: {row.path}")
        if content_hash(path.read_bytes()) != row.archive_hash:
            raise ValueError(f"Snapshot archive failed hash validation: {row.path}")
        page_ids.add(row.page_id)
        record_ids.add(row.warc_record_id)
        pages.append(
            SnapshotPage(
                path=path,
                page_id=row.page_id,
                source_id=row.source_id,
                url=row.url,
                title=row.title,
                text=row.text,
                warc_record_id=row.warc_record_id,
                fetched_at=row.fetched_at,
                content_hash=row.content_hash,
                robots=row.robots,
                archive_hash=row.archive_hash,
            )
        )
    return SnapshotRepo(pages)


def load_snapshot_manifest(manifest: Path, root: Path) -> SnapshotRepo:
    """Load a file-backed manifest using the same checks as a stored snapshot."""
    raw = cast(
        object,
        yaml.safe_load(manifest.read_text(encoding="utf-8")),  # pyright: ignore[reportUnknownMemberType]
    )
    return snapshot_from_manifest(raw, root)
