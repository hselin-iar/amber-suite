"""Step 3 tests: PPI series selection, proxy basket, exposure band, carry check (X8, X20-X25)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from amber.core.contract.tasks.bid_leveling import EscFields
from amber.specialists.bid_leveling.config import load_bl_config
from amber.specialists.bid_leveling.domain.escalation import (
    carry_check,
    exposure_band,
    proxy_basket_series,
    select_series,
)
from amber.specialists.bid_leveling.models import MonthlyPoint, MonthlySeries, PpiSnapshot

ROOT = Path(__file__).resolve().parents[3]


def _make_series(
    series_id: str, values: list[tuple[str, str, bool]], *, successor: str | None = None
) -> MonthlySeries:
    return MonthlySeries(
        series_id=series_id,
        points=tuple(MonthlyPoint(month=m, value=Decimal(v), preliminary=p) for m, v, p in values),  # type: ignore[arg-type]
        title=series_id,
        base_period="1982=100",
        seasonal="NSA",
        successor_series_id=successor,
    )


def _sample_snapshot() -> PpiSnapshot:
    # Build 61 months starting 2021-11 .. 2026-11
    pts_a: list[tuple[str, str, bool]] = []
    pts_b: list[tuple[str, str, bool]] = []
    val_a = Decimal("100.0")
    val_b = Decimal("200.0")
    for idx in range(61):
        year = 2021 + (10 + idx) // 12
        month = (10 + idx) % 12 + 1
        ym = f"{year:04d}-{month:02d}"
        prelim = idx >= 58  # last 3 months preliminary
        val_a += Decimal("0.5") if idx < 50 else Decimal("1.0")
        val_b += Decimal("0.2")
        pts_a.append((ym, str(val_a), prelim))
        pts_b.append((ym, str(val_b), prelim))
    return PpiSnapshot(
        snapshot_id="SNAP-SYN-1",
        as_of=date(2026, 11, 18),
        series={
            "WPU1194": _make_series("WPU1194", pts_a),
            "PCU3353123353123": _make_series("PCU3353123353123", pts_b),
            "WPU1175": _make_series("WPU1175", pts_a),
            "WPU1174": _make_series("WPU1174", pts_a),
            "DISC-OLD": _make_series("DISC-OLD", pts_a[:12], successor="WPU1174"),
        },
        content_hash="sha256:syn1",
    )


def test_tier1_named_alias_and_tier2_genset_basket() -> None:
    cfg = load_bl_config(ROOT / "config")
    snap = _sample_snapshot()

    # Tier 1 exact series / alias
    ch1 = select_series(EscFields(series_id="WPU1174"), "transformer_dry", cfg, snap, None)
    assert ch1.tier == 1
    assert ch1.series_ids == ("WPU1174",)

    ch_alias = select_series(EscFields(series_id="copper"), "switchgear_lv", cfg, snap, None)
    assert ch_alias.tier == 1
    assert ch_alias.series_ids == ("WPU102",)

    # X22: diesel genset no named series -> tier 2 basket proxy
    ch_gen = select_series(EscFields(), "generator_diesel", cfg, snap, None)
    assert ch_gen.tier == 2
    assert ch_gen.series_ids == ("WPU1194", "PCU3353123353123", "WPU1175")
    assert ch_gen.weights == (Decimal("0.50"), Decimal("0.30"), Decimal("0.20"))
    assert ch_gen.proxy is True

    # X20: cites LME -> tier 3 unquantified
    ch_lme = select_series(EscFields(cites_lme=True), "generator_diesel", cfg, snap, None)
    assert ch_lme.tier == 3
    assert ch_lme.basis == "unquantified"


def test_exposure_band_cap_and_preliminary_and_carry() -> None:
    cfg = load_bl_config(ROOT / "config")
    snap = _sample_snapshot()
    ch = select_series(EscFields(), "generator_diesel", cfg, snap, None)

    band = exposure_band(
        p0=Decimal("100000"),
        fixed_share=Decimal("0.20"),
        series=ch,
        horizon_months=12,
        cap_pct=Decimal("0.04"),
        floor_pct=None,
        snapshot=snap,
        cfg=cfg,
    )
    assert band.preliminary is True
    assert band.high is not None
    assert band.high <= Decimal("4000.00")

    # X8: cap only with no index
    unc_ch = select_series(
        EscFields(trigger="Price in effect at shipment", cap_pct=Decimal("0.06")),
        "other",
        cfg,
        snap,
        None,
    )
    del unc_ch
    capped = exposure_band(
        p0=Decimal("100000"),
        fixed_share=Decimal("0.0"),
        series=select_series(
            EscFields(cites_lme=True, cap_pct=Decimal("0.06")), "other", cfg, snap, None
        ),
        horizon_months=None,
        cap_pct=Decimal("0.06"),
        floor_pct=None,
        snapshot=snap,
        cfg=cfg,
    )
    assert capped.basis == "capped"
    assert capped.high == Decimal("6000.00")

    # X23: carry check
    carried = _make_series(
        "CARRY",
        [("2026-09", "100.0", False), ("2026-10", "105.0", False), ("2026-11", "105.0", True)],
    )
    assert carry_check(carried) is True
    clean_s = _make_series("CLEAN", [("2026-09", "100.0", False), ("2026-10", "101.0", False)])
    assert carry_check(clean_s) is False

    # Basket rebase checks
    basket_series = proxy_basket_series(
        list(zip(ch.series_ids, ch.weights, strict=True)),
        "2022-11",
        snap,
    )
    assert len(basket_series.points) > 0
