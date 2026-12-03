"""Read explicit SAM exclusion observations from an independently pinned local capture."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import Field, TypeAdapter

from amber.core.contract import StrictModel
from amber.specialists.prequal.adapters.base import SnapshotManifest

SAM_EXCLUSIONS = "sam_exclusions"


class ExclusionRow(StrictModel):
    snapshot_id: str = Field(min_length=1)
    record_ref: str = Field(min_length=1)
    content_hash: str = Field(min_length=1)
    uei: str = Field(pattern=r"^[A-Z0-9]{12}$")
    legal_name: str | None = None
    exclusion_status: Literal["active"]
    effective_on: date
    valid_until: date


class ExclusionCoverage(StrictModel):
    snapshot_id: str = Field(min_length=1)
    registry_source_id: Literal["sam_exclusions"]
    content_hash: str = Field(min_length=1)
    uei: str = Field(pattern=r"^[A-Z0-9]{12}$")
    query_basis: Literal["identifier"]
    outcome: Literal["no_match"]
    coverage_note: str = Field(min_length=1, max_length=200)
    effective_on: date
    valid_until: date


@dataclass
class SamExclusionSnapshot:
    snapshot_id: str
    records: tuple[ExclusionRow | ExclusionCoverage, ...]

    source_id: str = field(default=SAM_EXCLUSIONS, init=False)

    @classmethod
    def load(cls, path: Path, manifest: SnapshotManifest, *, as_of: date) -> "SamExclusionSnapshot":
        if manifest.source_id != SAM_EXCLUSIONS or not manifest.snapshot_id:
            raise ValueError("SAM exclusion capture must name its source and snapshot")
        if manifest.as_of > as_of:
            raise ValueError("SAM exclusion capture is newer than the assessment date")
        raw = path.read_bytes()
        if "sha256:" + sha256(raw).hexdigest() != manifest.content_hash:
            raise ValueError("SAM exclusion capture hash does not match its manifest")
        records = TypeAdapter(tuple[ExclusionRow | ExclusionCoverage, ...]).validate_json(raw)
        hashes: set[str] = set()
        for record in records:
            if record.snapshot_id != manifest.snapshot_id or record.content_hash in hashes:
                raise ValueError("SAM exclusion records must belong to the snapshot and be unique")
            if record.effective_on > record.valid_until:
                raise ValueError("SAM exclusion record has an invalid effective window")
            hashes.add(record.content_hash)
        return cls(manifest.snapshot_id, records)

    def verifier_manifest(self) -> dict[str, Mapping[str, object]]:
        return {record.content_hash: record.model_dump(mode="json") for record in self.records}

    async def query(self, query: Mapping[str, str]) -> list[Mapping[str, object]]:
        if query.get("snapshot_id") != self.snapshot_id:
            return []
        if set(query) == {"snapshot_id", "uei"}:
            return [
                record.model_dump(mode="json")
                for record in self.records
                if record.uei == query["uei"]
            ]
        if set(query) == {"snapshot_id", "name"} and query["name"].strip():
            # The assessment applies the configured fuzzy-match threshold to each named row.
            return [
                record.model_dump(mode="json")
                for record in self.records
                if isinstance(record, ExclusionRow) and record.legal_name
            ]
        return []
