"""Generate or refresh BLS PPI snapshot fixtures (cloud offline snapshot tool; DOC3 §P.5, §P.12)."""

from __future__ import annotations

import argparse
import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from amber.core.contract.ids import canonical_json

SYNTHETIC_SERIES: dict[str, dict[str, Any]] = {
    "WPU1194": {
        "exact_title": "Internal combustion engines (synthetic)",
        "base_period": "1982=100",
        "seasonal": "NSA",
    },
    "PCU3353123353123": {
        "exact_title": "Motors and generators / generator sets (synthetic)",
        "base_period": "198306=100",
        "seasonal": "NSA",
    },
    "WPU1175": {
        "exact_title": "Switchgear and switchboard apparatus (synthetic)",
        "base_period": "1982=100",
        "seasonal": "NSA",
    },
    "WPU1174": {
        "exact_title": "Transformers and power regulators (synthetic)",
        "base_period": "1982=100",
        "seasonal": "NSA",
    },
    "WPU117": {
        "exact_title": "Electrical machinery and equipment (synthetic)",
        "base_period": "1982=100",
        "seasonal": "NSA",
    },
    "PCU333415333415": {
        "exact_title": "Air-conditioning and refrigeration equipment (synthetic)",
        "base_period": "198212=100",
        "seasonal": "NSA",
    },
    "WPU102": {
        "exact_title": "Nonferrous metals (synthetic carry test)",
        "base_period": "1982=100",
        "seasonal": "NSA",
    },
}


def build_synthetic_snapshot() -> dict[str, Any]:
    """Construct a deterministic 61-month synthetic PPI snapshot with preliminary & carry flags."""
    series_out: dict[str, Any] = {}
    for s_idx, (sid, meta) in enumerate(SYNTHETIC_SERIES.items()):
        values: dict[str, dict[str, Any]] = {}
        cur = Decimal("200.0") + Decimal(s_idx * 15)
        for m_idx in range(61):
            year = 2021 + (10 + m_idx) // 12
            month = (10 + m_idx) % 12 + 1
            ym = f"{year:04d}-{month:02d}"
            prelim = m_idx >= 57  # last 4 months preliminary (X24)
            if sid == "WPU102" and m_idx == 60:
                pass  # consecutive identical values triggers BL-IDX-CARRY (X23)
            else:
                step = Decimal("1.1") if m_idx >= 48 else Decimal("0.5")
                cur = (cur + step).quantize(Decimal("0.1"))
            values[ym] = {"value": str(cur), "preliminary": prelim}
        series_out[sid] = {
            **meta,
            "values": values,
        }

    return {
        "snapshot_id": "SYN-PPI-2026-11",
        "as_of": "2026-11-18",
        "source_id": "bls_ppi",
        "content_hash": "sha256:"
        + hashlib.sha256(canonical_json(series_out).encode("utf-8")).hexdigest(),
        "series": series_out,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Write BLS PPI snapshot JSON")
    parser.add_argument(
        "--synthetic", action="store_true", help="Write deterministic synthetic snapshot"
    )
    parser.add_argument(
        "--out",
        default="data/snapshots/ppi/syn_ppi_2026_11.json",
        help="Output snapshot JSON path",
    )
    args = parser.parse_args()
    if not args.synthetic:
        raise SystemExit("Only --synthetic offline generation is enabled in sandbox mode.")
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    snap = build_synthetic_snapshot()
    out_path.write_text(json.dumps(snap, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {out_path} ({snap['content_hash']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
