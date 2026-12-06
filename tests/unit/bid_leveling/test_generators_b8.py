"""B8 unit tests for bid_leveling synthetic generators & multi-format renderers (DOC4 B8)."""

from __future__ import annotations

import hashlib
import zipfile
from fractions import Fraction
from io import BytesIO
from pathlib import Path

from amber.eval.bid_leveling_recompute import recompute_range
from amber.generator.case import write_case
from amber.generator.families import get_family, load_families
from amber.generator.families.bid_leveling._common import BASELINE_LINES_BY_EQ
from amber.generator.render.bid_leveling import (
    QuoteLine,
    render_docx_quote,
    render_scanned_quote_png,
)

BL_FAMILIES = (
    "bid_leveling.genset_dealer_quote",
    "bid_leveling.switchgear_lineup_quote",
    "bid_leveling.mdb_price_schedule",
    "bid_leveling.letter_only_quote",
    "bid_leveling.spreadsheet_bid_form",
    "bid_leveling.mixed_package",
)


def _hashes(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_bid_leveling_families_registered_and_deterministic(tmp_path: Path) -> None:
    load_families()
    for fname in BL_FAMILIES:
        fam = get_family(fname)
        c1 = fam.generate(1, fam.params_model())
        c2 = fam.generate(1, fam.params_model())
        slug = fname.split(".")[-1]
        assert _hashes(write_case(c1, tmp_path / f"{slug}_a")) == _hashes(
            write_case(c2, tmp_path / f"{slug}_b")
        )


def test_bid_leveling_clean_share_and_recompute_agreement() -> None:
    load_families()
    fam = get_family("bid_leveling.genset_dealer_quote")
    cases = [fam.generate(s, fam.params_model()) for s in range(20)]
    clean_cases = [c for c in cases if any(r.finding_type == "leveled_range" for r in c.key.rows)]
    assert len(clean_cases) >= 6  # >=30% clean package share per DOC3 §P.10

    base_sum = sum(amt for _, _, amt in BASELINE_LINES_BY_EQ["genset"])
    rec = recompute_range("BID-A", base_sum, stated=[0])
    assert rec.low == Fraction(base_sum)
    assert rec.range_open is False


def test_bid_leveling_docx_and_scanned_png_renderers_are_deterministic() -> None:
    lines = [QuoteLine(label="26 32 15 Generator Assembly", amount_text="$420,000.00")]
    d1 = render_docx_quote(
        vendor_name="SYN-Alpha Power", bidder_id="BID-A", lines=lines, clauses=["ARO 20 weeks"]
    )
    d2 = render_docx_quote(
        vendor_name="SYN-Alpha Power", bidder_id="BID-A", lines=lines, clauses=["ARO 20 weeks"]
    )
    assert d1 == d2
    with zipfile.ZipFile(BytesIO(d1)) as zf:
        assert "word/document.xml" in zf.namelist()
        assert b"SYN-Alpha Power" in zf.read("word/document.xml")

    png1 = render_scanned_quote_png(
        seed=5,
        vendor_name="SYN-Beta Corp",
        bidder_id="BID-B",
        lines=lines,
        stated_total="$420,000.00",
        clauses=[],
    )
    png2 = render_scanned_quote_png(
        seed=5,
        vendor_name="SYN-Beta Corp",
        bidder_id="BID-B",
        lines=lines,
        stated_total="$420,000.00",
        clauses=[],
    )
    assert png1.startswith(b"\x89PNG\r\n\x1a\n")
    assert png1 == png2
