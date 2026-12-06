"""Unit tests for structured PdCondition parsing and comparison."""

from decimal import Decimal

from amber.core.contract.tasks.product_discovery import PdCondition
from amber.specialists.product_discovery.domain.conditions import compare, parse_condition


def test_parse_condition_extracts_generator_and_acoustic_fields() -> None:
    cond = parse_condition("ISO 8528-1 ESP, 0.8 pf, 100% load, 40 deg C ambient, 1000 m altitude")
    assert cond.rating_class == "ISO_ESP"
    assert cond.pf == Decimal("0.8")
    assert cond.load_pct == Decimal("100")
    assert cond.ambient_c == Decimal("40")
    assert cond.altitude_m == Decimal("1000")

    acoustic = parse_condition("free field sound pressure at 480 V 60 Hz", unit_raw="dB(A)")
    assert acoustic.weighting == "A"
    assert acoustic.measurement == "free_field"
    assert acoustic.system_voltage_v == Decimal("480")
    assert acoustic.frequency_hz == Decimal("60")


def test_parse_condition_extracts_egsa_and_chiller_references() -> None:
    egsa = parse_condition("EGSA prime, UL 2200")
    assert egsa.rating_class == "EGSA_prime"
    assert egsa.test_standard == "UL 2200"

    chiller = parse_condition("at standard rating conditions, AHRI 550/590")
    assert chiller.rating_conditions_ref == "standard rating conditions"
    assert chiller.test_standard == "AHRI 550/590"


def test_compare_conditions_distinguishes_match_conflict_and_unstated() -> None:
    req = PdCondition(rating_class="ISO_ESP", pf=Decimal("0.8"))
    assert compare(req, PdCondition(rating_class="ISO_ESP", pf=Decimal("0.8"))).verdict == "MATCH"
    conflict = compare(req, PdCondition(rating_class="ISO_PRP", pf=Decimal("0.8")))
    assert conflict.verdict == "CONFLICT"
    assert conflict.keys == ("rating_class",)
    unstated = compare(req, PdCondition(rating_class="ISO_ESP"))
    assert unstated.verdict == "UNSTATED"
    assert unstated.keys == ("pf",)
