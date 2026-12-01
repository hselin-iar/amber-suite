"""Read offline registry rows with explicit column and snapshot provenance."""

import csv
from datetime import date
from hashlib import sha256
from io import StringIO
from pathlib import Path
from typing import cast

import yaml
from pydantic import Field

from amber.core.contract import StrictModel
from amber.core.contract.tasks.prequal import Sha256


class SnapshotManifest(StrictModel):
    snapshot_id: str
    source_id: str
    as_of: date
    content_hash: Sha256


class RegistryRow(StrictModel):
    record_ref: str
    fields: dict[str, str]


class RegistrySnapshot(StrictModel):
    manifest: SnapshotManifest
    coverage_note: str
    records: tuple[RegistryRow, ...]


class RegistryAdapter(StrictModel):
    source_id: str
    record_ref_column: str
    columns: dict[str, str]
    coverage_note: str = Field(min_length=1, max_length=200)

    @classmethod
    def from_file(cls, path: Path) -> "RegistryAdapter":
        raw = cast(object, yaml.safe_load(path.read_bytes()))  # pyright: ignore[reportUnknownMemberType]
        return cls.model_validate(raw)

    def load_snapshot(
        self,
        path: Path,
        manifest: SnapshotManifest,
        *,
        as_of: date,
    ) -> RegistrySnapshot:
        if manifest.source_id != self.source_id:
            raise ValueError("Snapshot source does not match the adapter")
        if manifest.as_of > as_of:
            raise ValueError("Snapshot is newer than the assessment as-of date")
        raw = path.read_bytes()
        if "sha256:" + sha256(raw).hexdigest() != manifest.content_hash:
            raise ValueError("Snapshot content hash does not match its manifest")
        reader = csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline=""))
        required = {self.record_ref_column, *self.columns}
        headers = reader.fieldnames or []
        if not required.issubset(headers) or len(set(headers)) != len(headers):
            raise ValueError("Snapshot columns do not match the adapter map")
        records: list[RegistryRow] = []
        seen: set[str] = set()
        for row in reader:
            ref = (row.get(self.record_ref_column) or "").strip()
            if not ref or ref in seen:
                raise ValueError("Snapshot record references must be present and unique")
            if None in row or any(row.get(key) is None for key in required):
                raise ValueError("Snapshot row does not match its headers")
            seen.add(ref)
            fields = {field: row[column].strip() for column, field in self.columns.items()}
            records.append(RegistryRow(record_ref=ref, fields=fields))
        return RegistrySnapshot(
            manifest=manifest, coverage_note=self.coverage_note, records=tuple(records)
        )
