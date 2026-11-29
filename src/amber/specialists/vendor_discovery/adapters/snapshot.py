"""Read and index verified offline vendor registry snapshots."""

import csv
from datetime import date
from hashlib import sha256
from io import StringIO
from pathlib import Path
from typing import cast

import yaml
from pydantic import Field

from amber.core.contract import StrictModel


class RegistryColumns(StrictModel):
    source_id: str
    record_ref_column: str
    columns: dict[str, str]
    coverage_note: str = Field(min_length=1, max_length=200)
    active_terms: list[str]
    inactive_terms: list[str]

    @classmethod
    def from_file(cls, path: Path) -> "RegistryColumns":
        data = cast(object, yaml.safe_load(path.read_bytes()))  # pyright: ignore[reportUnknownMemberType]
        return cls.model_validate(data)


class RegistryRow(StrictModel):
    record_ref: str
    fields: dict[str, str]


class RegistrySnapshot(StrictModel):
    source_id: str
    snapshot_id: str
    as_of: date
    content_hash: str
    coverage_note: str
    rows: tuple[RegistryRow, ...]


def load_snapshot(
    file: Path,
    *,
    source_id: str,
    snapshot_id: str,
    as_of: date,
    today: date,
    content_hash: str,
    columns: dict[str, str],
    record_ref_column: str,
    coverage_note: str,
) -> RegistrySnapshot:
    raw = file.read_bytes()
    if as_of > today:
        raise ValueError("Snapshot is newer than the assessment date")
    if "sha256:" + sha256(raw).hexdigest() != content_hash:
        raise ValueError("Snapshot hash mismatch")
    if not coverage_note.strip():
        raise ValueError("Coverage note is required")
    reader = csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline=""))
    required = set(columns) | {record_ref_column}
    header = reader.fieldnames or []
    if not required.issubset(header) or len(header) != len(set(header)):
        raise ValueError("Invalid snapshot header")
    rows: dict[str, RegistryRow] = {}
    for row in reader:
        ref = (row.get(record_ref_column) or "").strip()
        if not ref or ref in rows or None in row or any(row.get(key) is None for key in required):
            raise ValueError("Invalid snapshot record")
        rows[ref] = RegistryRow(
            record_ref=ref, fields={dest: row[src].strip() for src, dest in columns.items()}
        )
    return RegistrySnapshot(
        source_id=source_id,
        snapshot_id=snapshot_id,
        as_of=as_of,
        content_hash=content_hash,
        coverage_note=coverage_note,
        rows=tuple(rows.values()),
    )


def load_registry_snapshot(
    path: Path,
    columns: RegistryColumns,
    *,
    snapshot_id: str,
    as_of: date,
    today: date,
    content_hash: str,
) -> RegistrySnapshot:
    return load_snapshot(
        path,
        source_id=columns.source_id,
        snapshot_id=snapshot_id,
        as_of=as_of,
        today=today,
        content_hash=content_hash,
        columns=columns.columns,
        record_ref_column=columns.record_ref_column,
        coverage_note=columns.coverage_note,
    )


class DiscoveryIndex:
    def __init__(self, snapshot: RegistrySnapshot) -> None:
        self.snapshot = snapshot
        self._fields: dict[tuple[str, str], list[RegistryRow]] = {}
        for row in snapshot.rows:
            for field, value in row.fields.items():
                if value:
                    self._fields.setdefault((field, value.casefold()), []).append(row)

    def lookup(self, field: str, value: str) -> tuple[RegistryRow, ...]:
        return tuple(self._fields.get((field, value.casefold()), ()))
