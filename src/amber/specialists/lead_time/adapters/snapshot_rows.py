"""Validate pre-verified rows before loading them through EvidenceRowRepo."""

from collections.abc import Iterable
from dataclasses import asdict
from math import isfinite
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from amber.core.contract.tasks.lead_time import SUBCLASS_TO_COARSE, EvidenceRowRecord
from amber.core.store import EvidenceRowRecord as StoredRow
from amber.core.store import EvidenceRowRepo, SchemaInvalid

_STORE_RANKS = {"R1": 1, "R2": 2, "R3": 3, "R4": 4}


def read_snapshot_rows(path: Path, snapshot_id: str) -> tuple[StoredRow, ...]:
    rows: dict[str, StoredRow] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = EvidenceRowRecord.model_validate_json(line)
        except ValidationError as exc:
            raise ValueError(f"Invalid snapshot row at line {number}") from exc
        if row.row_id in rows:
            raise ValueError(f"Duplicate snapshot row ID at line {number}")
        try:
            rows[row.row_id] = _stored_row(row, snapshot_id)
        except ValueError as exc:
            raise ValueError(f"Invalid snapshot row at line {number}: {exc}") from exc
    return tuple(rows.values())


def _stored_row(row: EvidenceRowRecord, snapshot_id: str) -> StoredRow:
    if not row.verified or row.snapshot_id not in (None, snapshot_id):
        raise ValueError("Unverified or misattributed snapshot row")
    low, high = float(row.low_weeks), float(row.high_weeks)
    if not (
        isfinite(low) and isfinite(high) and 0 < low <= high and row.as_of_start <= row.as_of_end
    ):
        raise ValueError("Invalid evidence bounds")
    return StoredRow(
        row_id=row.row_id,
        source_id=row.source_id,
        equipment_class=SUBCLASS_TO_COARSE[row.equipment_class],
        content_hash=row.content_hash,
        url=row.url,
        publisher=row.publisher,
        original_source_key=row.original_source_key,
        original_source_name=row.original_source_name,
        publish_date=row.publish_date,
        as_of_start=row.as_of_start,
        as_of_end=row.as_of_end,
        retrieved_at=row.retrieved_at,
        page_quote=row.page_quote,
        size_band=row.size_band,
        construction=row.construction,
        low_weeks=low,
        high_weeks=high,
        point_value=low if row.point_value else None,
        open_ended=row.open_ended,
        clock_start_event=row.clock_start_event,
        clock_end_event=row.clock_end_event,
        clock_phrase_quote=row.clock_phrase_quote,
        rank=_STORE_RANKS.get(row.rank),
        tier=row.tier,
        verified=True,
        snapshot_id=snapshot_id,
        verifier_log={
            **row.verifier_log,
            "equipment_subclass": row.equipment_class,
            "rank": row.rank,
        },
    )


def _check_existing(previous: StoredRow, proposed: StoredRow) -> None:
    if asdict(previous) != asdict(proposed):
        raise SchemaInvalid(
            f"Snapshot row ID {proposed.row_id!r} is already used by different evidence"
        )


async def load_snapshot_rows(path: Path, snapshot_id: str, repo: EvidenceRowRepo) -> int:
    return await _persist_rows(read_snapshot_rows(path, snapshot_id), repo)


async def persist_verified_rows(
    rows: Iterable[EvidenceRowRecord], snapshot_id: str, repo: EvidenceRowRepo
) -> int:
    return await _persist_rows(tuple(_stored_row(row, snapshot_id) for row in rows), repo)


async def _persist_rows(rows: Iterable[StoredRow], repo: EvidenceRowRepo) -> int:
    added = 0
    for row in rows:
        existing = repo.get(row.row_id)
        if existing is not None:
            _check_existing(existing, row)
            continue
        try:
            await repo.add(row)
        except IntegrityError:
            existing = repo.get(row.row_id)
            if existing is None:
                raise
            _check_existing(existing, row)
        else:
            added += 1
    return added
