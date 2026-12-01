"""Step 8 tests: synthetic PPI snapshot script, ppi_snapshot adapter, synonyms, aliases."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from amber.core.contract.tasks.bid_leveling import EscFields
from amber.specialists.bid_leveling.adapters.aliases import load_aliases
from amber.specialists.bid_leveling.adapters.ppi_snapshot import load_ppi_snapshot
from amber.specialists.bid_leveling.adapters.synonyms import load_synonyms
from amber.specialists.bid_leveling.config import load_bl_config
from amber.specialists.bid_leveling.domain.escalation import exposure_band, select_series

ROOT = Path(__file__).resolve().parents[3]


def test_ppi_snapshot_exposure_preliminary_and_carry_flags() -> None:
    cfg = load_bl_config(ROOT / "config")
    aliases = load_aliases(ROOT / "config")
    synonyms = load_synonyms(ROOT / "config")
    assert "WPU1174" in {a.series_id for a in aliases.values()}
    assert "X-OFL" in synonyms

    snap_path = ROOT / "data" / "snapshots" / "ppi" / "syn_ppi_2026_11.json"
    snap = load_ppi_snapshot(snap_path)
    assert snap.as_of == date(2026, 11, 18)
    assert snap.series["WPU1194"].seasonal == "NSA"

    # Tier 2 genset basket on synthetic snapshot -> preliminary=True
    ch_gen = select_series(EscFields(), "generator_diesel", cfg, snap)
    band = exposure_band(
        Decimal("250000"),
        Decimal("0.10"),
        ch_gen,
        12,
        None,
        None,
        snap,
        cfg,
    )
    assert band.preliminary is True
    assert band.proxy is True
    assert band.high is not None

    # Series with carried consecutive values triggers suspect flag (BL-IDX-CARRY)
    ch_carry = select_series(EscFields(series_id="WPU102"), "switchgear_lv", cfg, snap)
    band_carry = exposure_band(
        Decimal("100000"),
        Decimal("0"),
        ch_carry,
        12,
        None,
        None,
        snap,
        cfg,
    )
    assert band_carry.suspect is True
