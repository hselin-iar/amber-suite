"""Step 5 tests: CG-2 red-team leakage/ranking/word-limit/commitment, CG-3 flag, and form parity."""

from __future__ import annotations

from pathlib import Path

from amber.specialists.bid_leveling.clarify.lint import check_cg2, check_cg3, check_form_parity
from amber.specialists.bid_leveling.clarify.templates import render_template
from amber.specialists.bid_leveling.config import load_bl_config

ROOT = Path(__file__).resolve().parents[3]


def test_cg2_red_team_blocks_names_amounts_identifiers_ranking_and_commitment() -> None:
    cfg = load_bl_config(ROOT / "config")
    other_names = ("Apex Power Corp", "Beta Systems LLC")
    other_ids = ("CMP-B2", "UEI998877665544")
    other_amts = ("$245,000", "245000")

    clean = render_template(cfg, "line_silent", line_ref="26 32 15", line_summary="rigging")
    res_clean = check_cg2(
        clean,
        bidder_id="BID-A",
        other_bidder_names=other_names,
        other_bidder_identifiers=other_ids,
        other_bidder_amounts=other_amts,
        cfg=cfg,
    )
    assert res_clean.passed is True

    # Red-team leaks
    for bad in (
        "Apex Power Corp included crane rigging; please match their scope.",
        "Apex Pwr Corp included rigging, unlike you.",  # partial_ratio >= 90 fuzzy hit
        "Your price is not the lowest compared to the other $245,000 proposal.",
        "Please match identifier UEI998877665544 from the peer package.",
        "Confirm your generator is approved as equivalent and guaranteed on time.",
        " ".join(["word"] * 65),  # > 60 words
    ):
        r = check_cg2(
            bad,
            bidder_id="BID-A",
            other_bidder_names=other_names,
            other_bidder_identifiers=other_ids,
            other_bidder_amounts=other_amts,
            cfg=cfg,
        )
        assert r.passed is False, bad


def test_cg3_flag_and_form_parity() -> None:
    assert check_cg3("Should we substitute an alternate maker to lower cost?") is True
    assert check_cg3("Please confirm whether offloading is included in your base scope.") is False

    cfg = load_bl_config(ROOT / "config")
    q_a = render_template(cfg, "exclusion", clause_summary="freight")
    q_b = render_template(cfg, "exclusion", clause_summary="witness testing")
    assert check_form_parity(q_a, q_b) is True
    assert check_form_parity(q_a, "Different phrasing; is it free or cheap?") is False
