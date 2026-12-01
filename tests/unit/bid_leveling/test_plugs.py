"""Step 3 tests: P2 owner-estimate bands, P3 peer bands, and basis validation (X16, D18)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from amber.specialists.bid_leveling.config import load_bl_config
from amber.specialists.bid_leveling.domain.plugs import (
    BasisRefs,
    p2_band,
    p3_peer_band,
    validate_basis,
)

ROOT = Path(__file__).resolve().parents[3]


def test_p2_band_stated_and_unknown_defaults_class3() -> None:
    cfg = load_bl_config(ROOT / "config")
    # Stated low-high wins over class formula
    assert p2_band(
        Decimal("1000"), "class_1", (Decimal("900"), Decimal("1150")), cfg.plug_bands
    ) == (
        Decimal("900"),
        Decimal("1150"),
    )
    # unknown -> class_3 (-15% / +20%)
    low, high = p2_band(Decimal("1000"), "unknown", None, cfg.plug_bands)
    assert (low, high) == (Decimal("850.00"), Decimal("1200.00"))


def test_p3_peer_band_requires_two_peers_min_max() -> None:
    assert p3_peer_band([]) is None
    assert p3_peer_band([Decimal("1000")]) is None
    assert p3_peer_band([Decimal("1200"), Decimal("950"), Decimal("1100")]) == (
        Decimal("950"),
        Decimal("1200"),
    )


def test_validate_basis_rules() -> None:
    ok_p1 = validate_basis("P1_stated", BasisRefs(evidence_ids=("E-1",)))
    assert ok_p1.ok is True
    bad_p1 = validate_basis("P1_stated", BasisRefs(evidence_ids=()))
    assert bad_p1.ok is False

    # D18: P4 requires decision_ref
    bad_p4 = validate_basis("P4_human", BasisRefs(decision_ref=None))
    assert bad_p4.ok is False
    ok_p4 = validate_basis("P4_human", BasisRefs(decision_ref="DEC-1"))
    assert ok_p4.ok is True

    # X16: P2 without estimate amount fails
    assert validate_basis("P2_owner_estimate", BasisRefs(estimate_present=False)).ok is False
