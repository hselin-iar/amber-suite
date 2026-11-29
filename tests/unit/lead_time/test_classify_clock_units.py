from decimal import Decimal
from pathlib import Path

from amber.core.contract.tasks.lead_time import Rating
from amber.specialists.lead_time.config import load_config
from amber.specialists.lead_time.domain.classify import build_class_key, size_band
from amber.specialists.lead_time.domain.clock import (
    map_end_phrase,
    map_start_phrase,
    resolve_day_type,
    resolve_unknown,
)
from amber.specialists.lead_time.domain.units import days_to_weeks, round_days, to_days

ROOT = Path(__file__).resolve().parents[3] / "config"


def test_size_band_converts_only_matching_dimensions() -> None:
    bands = load_config(ROOT).size_bands
    assert (
        size_band("generator_diesel", Rating(value=Decimal(2000), unit="kW"), None, bands).band
        == "1.5-3MW"
    )
    assert size_band(
        "generator_diesel", Rating(value=Decimal(4000), unit="kW"), None, bands
    ).above_top
    assert size_band("ups_static", Rating(value=Decimal(500), unit="kW"), None, bands).needs_rating


def test_build_class_key() -> None:
    assert (
        build_class_key("generator_diesel", "1.5-3MW", "unknown", "domestic", "witness_fat")
        == "generator_diesel|1.5-3MW|standard|domestic|witness_fat"
    )


def test_clock_phrases_and_conservative_defaults() -> None:
    table = load_config(ROOT).clock_phrases
    for phrase, event in [
        ("6 weeks ARO", "PO_PLACED"),
        ("after drawing approval", "SUBMITTAL_APPROVED"),
        ("release to manufacturing", "RELEASED_TO_PRODUCTION"),
    ]:
        assert map_start_phrase(phrase, table) == event
    assert map_start_phrase("around spring", table) == "UNKNOWN"
    assert map_end_phrase("delivery", "FCA", table) == ("SHIPPED", "LT-16")
    assert map_end_phrase("delivery", None, table) == ("UNKNOWN", None)
    assert map_end_phrase("delivery", "DAP", table) == ("DELIVERED_TO_SITE", None)
    assert map_end_phrase("to site IST acceptance", None, table) == ("ACCEPTED", None)
    assert resolve_day_type("unstated", "45 days ARO") == ("working", "LT-19")
    assert resolve_unknown("UNKNOWN", "UNKNOWN", "conservative") == (
        "SUBMITTAL_APPROVED",
        "SHIPPED",
        {"LT-03"},
    )


def test_to_days_and_rounding() -> None:
    assert to_days(Decimal(3), "weeks", months_to_days=Decimal("30.44")) == 21
    assert to_days(Decimal(2), "months", months_to_days=Decimal("30.44")) == Decimal("60.88")
    assert round_days(Decimal("1.1"), kind="p80") == 2
    assert round_days(Decimal("1.1"), kind="p50") == 1
    assert days_to_weeks(456) == Decimal("65.1")
