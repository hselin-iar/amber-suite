from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Protocol, TypedDict, cast

import yaml
from warcio.archiveiterator import ArchiveIterator  # pyright: ignore[reportMissingTypeStubs]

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


class _RecordHeaders(Protocol):
    def get_header(self, name: str) -> str | None: ...


class _HttpHeaders(_RecordHeaders, Protocol):
    def get_statuscode(self) -> str: ...


class _ArchiveRecord(Protocol):
    rec_type: str
    rec_headers: _RecordHeaders
    http_headers: _HttpHeaders | None

    def content_stream(self) -> BinaryIO: ...


class _ManifestPage(TypedDict):
    page_id: str
    source_id: str
    url: str
    title: str
    text: str
    path: str
    archive_hash: str
    warc_record_id: str
    fetched_at: datetime
    content_hash: str
    robots: Robots


def read_response(page: SnapshotPage) -> tuple[int, str | None, bytes] | None:
    with page.path.open("rb") as stream:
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


# TODO(SP2): Replace the in-memory manifest with the active SnapshotRepo.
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


def load_snapshot_manifest(manifest: Path, root: Path) -> SnapshotRepo:
    """Load the local synthetic manifest pending the SP2 repository."""
    data = cast(
        "dict[str, list[_ManifestPage]]",
        yaml.safe_load(manifest.read_text(encoding="utf-8")),  # pyright: ignore[reportUnknownMemberType]
    )
    root = root.resolve()
    pages: list[SnapshotPage] = []
    for row in data["pages"]:
        path = (root / row["path"]).resolve()
        if not path.is_relative_to(root) or content_hash(path.read_bytes()) != row["archive_hash"]:
            raise ValueError(f"Snapshot archive failed validation: {path}")
        pages.append(
            SnapshotPage(
                path=path,
                page_id=row["page_id"],
                source_id=row["source_id"],
                url=row["url"],
                title=row["title"],
                text=row["text"],
                warc_record_id=row["warc_record_id"],
                fetched_at=row["fetched_at"],
                content_hash=row["content_hash"],
                robots=row["robots"],
            )
        )
    return SnapshotRepo(pages)
