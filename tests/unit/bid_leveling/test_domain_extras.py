"""Step 3 tests: atomize, taxonomy, severity, mapping sweep, identifiers, and bands (D9a, D11)."""

from __future__ import annotations

from pathlib import Path

from amber.core.contract.tasks.bid_leveling import BidIdentifier
from amber.specialists.bid_leveling.config import load_bl_config
from amber.specialists.bid_leveling.domain.atomize import atomize_clauses
from amber.specialists.bid_leveling.domain.bands import estimate_band
from amber.specialists.bid_leveling.domain.identifiers import (
    to_lt_section,
    to_registry_jurisdiction,
    to_vendor_identifiers,
)
from amber.specialists.bid_leveling.domain.mapping import fuzzy_map_line, sweep_documents_for_line
from amber.specialists.bid_leveling.domain.severity import severity_for
from amber.specialists.bid_leveling.domain.taxonomy import classify_polarity_fallback

ROOT = Path(__file__).resolve().parents[3]


def test_atomize_splits_bullets_and_semicolons() -> None:
    text = (
        "- Excludes rigging and crane;\n- Excludes factory witness testing\n(1) Net 30 terms apply."
    )
    clauses = atomize_clauses(text, document_id="DOC-1", document_lineage_id="LIN-1", page=1)
    assert len(clauses) >= 3
    assert all(c.clause_id.startswith("cl-") for c in clauses)


def test_severity_and_taxonomy_fallback() -> None:
    sev_fs, dev_fs = severity_for("C-ESC", "federal_sealed", {})
    assert sev_fs == "blocking"
    assert dev_fs is True
    sev_pr, dev_pr = severity_for("C-ESC", "private", {})
    assert sev_pr == "review"
    assert dev_pr is False
    sev_terms, dev_terms = severity_for("C-TERMS", "private", {})
    assert sev_terms == "blocking"
    assert dev_terms is True

    assert classify_polarity_fallback("excluded") == "exclusion"
    assert classify_polarity_fallback("conditional") == "condition"
    assert classify_polarity_fallback("included") == "qualification"


def test_identifiers_and_mapping_and_bands() -> None:
    cfg = load_bl_config(ROOT / "config")
    assert to_lt_section("26 32 13.16") == "26 32 13"
    assert to_registry_jurisdiction("US", "US-VA") == "us_va"
    assert estimate_band("unknown", cfg.plug_bands) == cfg.plug_bands["class_3"]

    kept, dropped = to_vendor_identifiers(
        [
            BidIdentifier(scheme="UEI", value="ABC123456789"),  # 12 alnum valid
            BidIdentifier(scheme="UEI", value="SHORT11CHAR"),  # 11 chars -> dropped
            BidIdentifier(scheme="SEC_CIK", value="0001234567"),  # dropped for prequal
        ]
    )
    assert kept.uei == "ABC123456789"
    assert len(dropped) == 2

    score = fuzzy_map_line(
        "Furnish 2000 kW diesel generator", "Supply 2000 kW standby diesel generator"
    )
    assert score >= 0.75
    hits = sweep_documents_for_line(
        "X-OFL", ["Page 1 includes generator; offloading by crane excluded."], cfg
    )
    assert len(hits) >= 1
    assert any(h["matched_phrase"].lower() in ("offload", "offloading", "crane") for h in hits)
