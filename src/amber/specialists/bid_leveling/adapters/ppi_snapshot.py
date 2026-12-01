"""Offline/registry PPI snapshot loader and NSA/hash validator (DOC3 §P.5, §P.13 row 8)."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

from amber.core.contract.ids import canonical_json
from amber.specialists.bid_leveling.models import (
    MonthlyPoint,
    MonthlySeries,
    PpiSnapshot,
)

__all__ = ["load_ppi_snapshot", "parse_ppi_snapshot_dict"]


def parse_ppi_snapshot_dict(data: dict[str, Any]) -> PpiSnapshot:
    """Parse and validate a BLS PPI snapshot mapping (NSA basis and content hash)."""
    snapshot_id = str(data["snapshot_id"])
    as_of = date.fromisoformat(str(data["as_of"]))
    raw_series = cast(dict[str, Any], data["series"])
    series_map: dict[str, MonthlySeries] = {}

    for sid, entry_any in raw_series.items():
        entry = cast(dict[str, Any], entry_any)
        seasonal = str(entry.get("seasonal", "NSA"))
        if seasonal != "NSA":
            raise ValueError(f"PPI series {sid!r} seasonal must be 'NSA', got {seasonal!r}")
        raw_vals = cast(dict[str, Any], entry["values"])
        points = tuple(
            MonthlyPoint(
                month=str(ym),
                value=Decimal(str(cast(dict[str, Any], pt)["value"])),
                preliminary=bool(cast(dict[str, Any], pt).get("preliminary", False)),
            )
            for ym, pt in sorted(raw_vals.items())
        )
        series_map[sid] = MonthlySeries(
            series_id=sid,
            points=points,
            title=str(entry.get("exact_title", sid)),
            base_period=str(entry.get("base_period", "")),
            seasonal=seasonal,
            successor_series_id=(
                str(entry["successor_series_id"]) if entry.get("successor_series_id") else None
            ),
        )

    expected_hash = (
        "sha256:" + hashlib.sha256(canonical_json(raw_series).encode("utf-8")).hexdigest()
    )
    recorded_hash = str(data.get("content_hash", ""))
    if recorded_hash and recorded_hash != expected_hash:
        raise ValueError(
            f"PPI snapshot hash mismatch: expected {expected_hash}, got {recorded_hash}"
        )

    return PpiSnapshot(
        snapshot_id=snapshot_id,
        as_of=as_of,
        series=series_map,
        content_hash=expected_hash,
    )


def load_ppi_snapshot(path: str | Path) -> PpiSnapshot:
    """Read and validate a committable JSON PPI snapshot from disk (no network I/O)."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"PPI snapshot JSON must be an object: {path}")
    return parse_ppi_snapshot_dict(cast(dict[str, Any], raw))
