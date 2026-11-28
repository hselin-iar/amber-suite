from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import yaml

from warcio.archiveiterator import ArchiveIterator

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


def read_response(page: SnapshotPage):
    with page.path.open("rb") as stream:
        for record in ArchiveIterator(stream):
            if (record.rec_type == "response"
                    and record.rec_headers.get_header("WARC-Record-ID") == page.warc_record_id
                    and record.rec_headers.get_header("WARC-Target-URI") == page.url):
                headers = record.http_headers
                return int(headers.get_statuscode()), headers.get_header("Content-Type"), record.content_stream().read()
    return None


# TODO(SP2): Replace the in-memory manifest with the active SnapshotRepo.
class SnapshotRepo:
    def __init__(self, pages=()):
        self.pages = {page.page_id: page for page in pages}
        self._records = {page.warc_record_id: page for page in self.pages.values()}

    def read(self, record_id):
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
    rows = yaml.safe_load(manifest.read_text(encoding="utf-8"))["pages"]
    root = root.resolve()
    pages = []
    for row in rows:
        values = dict(row)
        path = (root / values.pop("path")).resolve()
        if not path.is_relative_to(root) or content_hash(path.read_bytes()) != values.pop("archive_hash"):
            raise ValueError(f"Snapshot archive failed validation: {path}")
        pages.append(SnapshotPage(path=path, **values))
    return SnapshotRepo(pages)
