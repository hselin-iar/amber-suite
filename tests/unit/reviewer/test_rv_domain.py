"""Pure domain (DOC3-RC §P.3.2, §P.3.3; §P.11 domain list)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, cast

import pytest
from hypothesis import given
from hypothesis import strategies as st

from amber.core.contract.tasks.reviewer import Tolerance
from amber.specialists.reviewer.config import ReviewerConfig
from amber.specialists.reviewer.consistency.registry import ConsistencyRow
from amber.specialists.reviewer.domain.atomize import atomize_claim
from amber.specialists.reviewer.domain.cache_key import review_cache_key
from amber.specialists.reviewer.domain.check_kinds import applicable, derive_check_kinds
from amber.specialists.reviewer.domain.compare import compare_pair
from amber.specialists.reviewer.domain.heterogeneity import band_cap, label
from amber.specialists.reviewer.domain.normalise import normalise
from amber.specialists.reviewer.domain.paths import resolve, type_matches
from amber.specialists.reviewer.domain.rounds import round_state
from amber.specialists.reviewer.domain.sampling import spot_check_pick
from amber.specialists.reviewer.domain.severity import max_severity, severity_for
from amber.specialists.reviewer.domain.units import Converted, Incompatible, convert
from amber.specialists.reviewer.models import Extracted, ReviewLinkRow
from tests.unit.reviewer.rv_helpers import view

CFG = ReviewerConfig.load()
BANDS = CFG.name_bands
ROWS = {r.field_key: r for r in CFG.registry.rows}


def _x(fid: str, *values: object, unit: str | None = None, **basis: object) -> Extracted:
    return Extracted(
        finding_id=fid,
        field="f",
        values=list(values),
        unit=unit,
        basis={k: [v] for k, v in basis.items()},
    )


# --- paths -------------------------------------------------------------------------------------


def test_paths() -> None:
    v = view(
        "F-1",
        "lead_time_prediction",
        "lead_time_estimate",
        payload={
            "a": {"b": 3},
            "stages": [{"source": "lead_time", "k": 1}, {"source": "other", "k": 2}],
        },
        values={"item_id": "IT-1"},
    )
    assert resolve(v, "payload.a.b") == [3]
    assert resolve(v, "payload.stages[*].k") == [1, 2]
    assert resolve(v, "payload.stages[source=lead_time].k") == [1]
    assert resolve(v, "values[field=item_id].value") == ["IT-1"]
    assert resolve(v, "confidence_kind") == ["judgment"]
    assert resolve(v, "payload.missing.x") == []
    assert resolve(v, "values[field=nope].value") == []
    assert resolve(v, "payload.a[") == []
    assert type_matches("verdict_*", "verdict_compliant")
    assert not type_matches("x", "y")


# --- normalise / units -------------------------------------------------------------------------


def test_normalise() -> None:
    assert normalise("iso_date", "2026-12-01").value == date(2026, 12, 1)
    assert not normalise("iso_date", "Dec 1").ok
    assert normalise("days", 63).value == Decimal(63)
    assert not normalise("days", True).ok
    assert not normalise("enum", {"a": 1}).ok
    assert normalise("enum", " PO_PLACED ").value == "PO_PLACED"


def test_units_kva_to_kw_is_incompatible() -> None:
    assert isinstance(convert(Decimal(500), "kVA", "kW"), Incompatible)
    out = convert(Decimal(2), "week", "day")
    assert isinstance(out, Converted)
    assert out.value == Decimal(14)


@given(st.decimals(min_value=Decimal("0.001"), max_value=Decimal(100000), places=3))
def test_units_there_and_back(value: Decimal) -> None:
    there = convert(value, "foot", "inch")
    assert isinstance(there, Converted)
    back = convert(there.value, "inch", "foot")
    assert isinstance(back, Converted)
    assert abs(back.value - value) <= Decimal("1e-9")


# --- compare (RC-13) ---------------------------------------------------------------------------


def _basis(cal: str) -> dict[str, str]:
    return {"start_event": "PO_PLACED", "end_event": "DELIVERED_TO_SITE", "calendar": cal}


def test_calendar_basis_differs_not_a_mismatch() -> None:
    a = _x("F-A", 10, **_basis("WORKING_DAYS"))
    b = _x("F-B", 14, **_basis("CALENDAR_DAYS"))
    res = compare_pair(ROWS["p50_days"], a, b, None, name_bands=BANDS)
    assert res.code_result == "needs_interpretation"
    assert res.basis_differs == ["calendar"]


def test_same_basis_mismatch_no_model() -> None:
    a = _x("F-A", 63, **_basis("CALENDAR_DAYS"))
    b = _x("F-B", 70, **_basis("CALENDAR_DAYS"))
    assert compare_pair(ROWS["p50_days"], a, b, None, name_bands=BANDS).code_result == "mismatch"
    same = _x("F-B", 63, **_basis("CALENDAR_DAYS"))
    assert compare_pair(ROWS["p50_days"], a, same, None, name_bands=BANDS).code_result == "equal"


def test_missing_basis_is_needs_interpretation() -> None:
    a = _x("F-A", 63, **_basis("CALENDAR_DAYS"))
    b = _x("F-B", 63)
    assert compare_pair(ROWS["p50_days"], a, b, None, name_bands=BANDS).basis_differs


def test_tolerance_and_weeks_vs_days() -> None:
    row = ROWS["p50_days"].model_copy(update={"unit": None})
    a = _x("F-A", 63, unit="day")
    b = _x("F-B", 9, unit="week")
    assert compare_pair(row, a, b, None, name_bands=BANDS).code_result == "equal"
    c = _x("F-B", 65, unit="day")
    assert compare_pair(row, a, c, None, name_bands=BANDS).code_result == "mismatch"
    tol = Tolerance(abs=Decimal(2), unit="day")
    res = compare_pair(row, a, c, tol, name_bands=BANDS)
    assert res.code_result == "equal"
    assert res.tolerance_used == {"abs": "2", "unit": "day"}
    k = _x("F-B", 9, unit="kVA")
    assert compare_pair(row, a, k, None, name_bands=BANDS).code_result == "needs_interpretation"


@pytest.mark.parametrize(
    ("va", "vb", "tol", "expected"),
    [
        # rel is taken of max(|a|, |b|): 0.095 * 110 = 10.45 >= 10, in either order
        (100, 110, Tolerance(rel=Decimal("0.095")), "equal"),
        (100, 111, Tolerance(rel=Decimal("0.095")), "mismatch"),
        (63, 65, Tolerance(abs=Decimal(2), unit="day"), "equal"),
        (63, 65, Tolerance(abs=Decimal(1), unit="day"), "mismatch"),
    ],
)
def test_tolerance_is_symmetric(va: int, vb: int, tol: Tolerance, expected: str) -> None:
    row = ROWS["p50_days"].model_copy(update={"unit": None})
    a, b = _x("F-A", va, unit="day"), _x("F-B", vb, unit="day")
    assert compare_pair(row, a, b, tol, name_bands=BANDS).code_result == expected
    assert compare_pair(row, b, a, tol, name_bands=BANDS).code_result == expected


def test_interpret_only_never_code_flag() -> None:
    for key in ("clock_start_event", "verdict_vs_cell", "verdict_vs_line_status"):
        row = ROWS[key]
        assert row.mode == "interpret_only"
        assert row.on_mismatch is None
    cc06 = ROWS["clock_start_event"]
    diff = compare_pair(
        cc06, _x("A", "PO_PLACED"), _x("B", "SUBMITTAL_APPROVED"), None, name_bands=BANDS
    )
    assert diff.code_result == "needs_interpretation"
    unk = compare_pair(cc06, _x("A", "PO_PLACED"), _x("B", "UNKNOWN"), None, name_bands=BANDS)
    assert unk.code_result == "needs_interpretation"
    eq = compare_pair(cc06, _x("A", "PO_PLACED"), _x("B", "PO_PLACED"), None, name_bands=BANDS)
    assert eq.code_result == "equal"
    cc08 = ROWS["verdict_vs_cell"]
    assert (
        compare_pair(
            cc08, _x("A", "compliant"), _x("B", "NOT_MET"), None, name_bands=BANDS
        ).code_result
        == "needs_interpretation"
    )
    assert (
        compare_pair(
            cc08, _x("A", "compliant"), _x("B", "MET_BY_EVIDENCE"), None, name_bands=BANDS
        ).code_result
        == "equal"
    )
    cc09 = ROWS["verdict_vs_line_status"]
    assert (
        compare_pair(
            cc09, _x("A", "compliant"), _x("B", "included"), None, name_bands=BANDS
        ).code_result
        == "needs_interpretation"
    )


def test_name_bands() -> None:
    row = ROWS["legal_name"]
    same = compare_pair(
        row,
        _x("A", "Acme Power Systems LLC"),
        _x("B", "ACME Power Systems, L.L.C."),
        None,
        name_bands=BANDS,
    )
    assert same.code_result == "equal"
    other = compare_pair(
        row,
        _x("A", "Acme Power Systems"),
        _x("B", "Zenith Electrical Supply"),
        None,
        name_bands=BANDS,
    )
    assert other.code_result == "mismatch"
    from amber.core.domain import name_match

    score = name_match("Acme Power Systems", "Acme Pwr Sistems").score
    assert score < 1
    mid = compare_pair(
        row,
        _x("A", "Acme Power Systems"),
        _x("B", "Acme Pwr Sistems"),
        None,
        name_bands=(score + Decimal("0.01"), score - Decimal("0.01")),
    )
    assert mid.code_result == "needs_interpretation"


def test_company_redirect() -> None:
    row = ROWS["company_id"]
    a, b = _x("A", "CMP-OLD"), _x("B", "CMP-NEW")
    unresolved = compare_pair(row, a, b, None, name_bands=BANDS)
    assert unresolved.code_result == "needs_interpretation"
    followed = compare_pair(row, a, b, None, name_bands=BANDS, redirects={"CMP-OLD": "CMP-NEW"})
    assert followed.code_result == "equal"
    real = compare_pair(row, a, b, None, name_bands=BANDS, redirects={})
    assert real.code_result == "mismatch"


def test_multiple_values_and_dates() -> None:
    row = ROWS["need_by_date"]
    a = _x("A", "2027-03-01")
    assert (
        compare_pair(row, a, _x("B", date(2027, 3, 1)), None, name_bands=BANDS).code_result
        == "equal"
    )
    assert (
        compare_pair(row, a, _x("B", "2027-03-02"), None, name_bands=BANDS).code_result
        == "mismatch"
    )
    mixed = compare_pair(row, a, _x("B", "2027-03-01", "soon"), None, name_bands=BANDS)
    assert mixed.code_result == "needs_interpretation"


def test_registry_rows_validate_shape() -> None:
    bad = ROWS["need_by_date"].model_dump()
    bad["mode"] = "interpret_only"
    with pytest.raises(ValueError, match="interpret_only"):
        ConsistencyRow.model_validate(bad)


# --- severity ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("type_", "row"),
    [
        ("partial_support", ("review", "review", "blocking")),
        ("source_mismatch", ("review", "blocking", "blocking")),
        ("cross_specialist_inconsistency", ("review", "blocking", "blocking")),
        ("polarity_mismatch", ("blocking", "blocking", "blocking")),
        ("memo_status_mismatch", ("blocking", "blocking", "blocking")),
        ("review_inconclusive", ("review", "review", "blocking")),
        ("no_challenge_raised", ("info", "info", "info")),
        ("spot_check_selected", ("info", "info", "info")),
        ("scope_creep", ("info", "info", "info")),
        ("reviewer_disagreement", ("blocking", "blocking", "blocking")),
    ],
)
def test_severity_table(type_: str, row: tuple[str, str, str]) -> None:
    got = tuple(severity_for(type_, t, CFG.severity_map) for t in ("info", "review", "blocking"))
    assert got == row


def test_severity_map_covers_every_type_and_max() -> None:
    from typing import get_args

    from amber.core.contract.tasks.reviewer import ReviewFindingType

    assert set(get_args(ReviewFindingType)) == set(CFG.severity_map)
    assert max_severity(["info", "blocking", "review"]) == "blocking"
    assert max_severity([]) == "info"


# --- heterogeneity, cache key, sampling --------------------------------------------------------


def test_heterogeneity() -> None:
    assert label("fa", "m1", "fb", "m2") == "different_family"
    assert label("fa", "m1", "fa", "m2") == "different_model_same_family"
    assert label("fa", "m1", "fa", "m1") == "same_model"
    assert label(None, None, "fb", "m2") == "same_model"  # E4 unknown producer
    cap = CFG.cap_band
    assert cap == "medium"
    assert band_cap("same_model", cap_band=cap) == "medium"
    assert band_cap("different_model_same_family", cap_band=cap) == "medium"
    assert band_cap("different_family", cap_band=cap) == "high"
    # the cap is the rule pack's value, not a constant
    assert band_cap("same_model", cap_band="low") == "low"


_KEY: dict[str, Any] = {
    "target_output_hash": "h",
    "check_kind": "source_support",
    "rubric_sha256": "r",
    "rule_pack_hash": "p",
    "prompt_version": "rv-0.3",
    "reviewer_model_id": "m",
    "checker": None,
    "order": "single",
    "trial_policy": "2",
}


def test_cache_key_every_input_matters() -> None:
    base = review_cache_key(**_KEY)
    assert base == review_cache_key(**dict(reversed(list(_KEY.items()))))
    for name in _KEY:
        changed = dict(_KEY, **{name: "other"})
        assert review_cache_key(**changed) != base, name


def test_sampling() -> None:
    ids = [f"F-{i}" for i in range(40)]
    first = spot_check_pick(ids, Decimal("0.05"), "corr-1", min_one=True)
    assert first == spot_check_pick(list(reversed(ids)), Decimal("0.05"), "corr-1", min_one=True)
    assert len(first) == 2
    assert len(spot_check_pick(ids[:3], Decimal("0.05"), "c", min_one=True)) == 1
    assert spot_check_pick(ids[:3], Decimal(0), "c", min_one=False) == []
    assert spot_check_pick([], Decimal("0.5"), "c", min_one=True) == []


# --- check kinds, atomize, rounds --------------------------------------------------------------


@pytest.mark.parametrize(
    ("spec", "type_", "payload", "kind", "expected"),
    [
        (
            "vendor_prequalification",
            "criterion_result",
            {"template": "experience_similar"},
            "judgment",
            ["source_support", "assumption"],
        ),
        ("lead_time_prediction", "quote_optimistic", {}, "judgment", ["assumption"]),
        (
            "bid_leveling",
            "line_mapping",
            {"agreement": "2/3"},
            "match",
            ["source_support", "equivalence"],
        ),
        ("bid_leveling", "line_mapping", {"agreement": "3/3"}, "match", []),
        ("bid_leveling", "ordering_statement", {}, "judgment", []),
        ("spec_submittal_compliance", "verdict_compliant", {}, "judgment", ["source_support"]),
        (
            "vendor_discovery",
            "vendor_candidate",
            {"role_basis": "SELF_CLAIMED"},
            "judgment",
            ["source_support"],
        ),
        ("prequal_unknown", "anything", {}, "judgment", ["source_support"]),
        ("prequal_unknown", "anything", {}, "extraction", []),
    ],
)
def test_check_kinds(
    spec: str, type_: str, payload: dict[str, object], kind: str, expected: list[str]
) -> None:
    v = view(
        "F-1",
        cast(Any, spec) if spec != "prequal_unknown" else None,
        type_,
        payload=payload,
        kind=kind,
    )
    assert derive_check_kinds(v, CFG.check_kind_defaults) == expected


def test_applicable() -> None:
    v = view("F-1", "bid_leveling", "exclusion")
    assert applicable("memo_line", v, memo_lines=False, scope_owner_known=True) == (
        False,
        "no_memo_lines",
    )
    assert applicable("scope_creep", v, memo_lines=False, scope_owner_known=False)[0] is False
    assert applicable("equivalence", v, memo_lines=False, scope_owner_known=False) == (True, "")


def test_atomize() -> None:
    v = view(
        "F-1",
        "lead_time_prediction",
        "lead_time_estimate",
        values={"lead_time_p50_weeks": 65.1, "lead_time_p80_weeks": 74.1},
    )
    out = atomize_claim(v, CFG.atomize_templates, max_sentences=3)
    assert out is not None
    assert out == [
        "The median lead time is 65.1 weeks.",
        "The 80th percentile lead time is 74.1 weeks.",
    ]
    assert atomize_claim(v, CFG.atomize_templates, max_sentences=1) == out[:1]
    none = atomize_claim(
        view("F-2", "bid_leveling", "exclusion"), CFG.atomize_templates, max_sentences=3
    )
    assert none is None


def _link(round_no: int, verdict: str, kind: str = "source_support") -> ReviewLinkRow:
    return ReviewLinkRow(
        review_finding_id=f"F-R{round_no}",
        target_finding_id="F-T",
        result_id="R-1",
        target_subject_key="SK-T",
        target_output_hash="h",
        check_kind=cast(Any, kind),
        verdict=cast(Any, verdict),
        rubric_version="rc-rubric-0.3",
        heterogeneity="different_family",
        round_no=round_no,
        correlation_id=f"C-{round_no}",
        cache_key="k",
    )


def test_rounds() -> None:
    assert round_state([], "source_support", rounds_max=2).round_no == 1
    one = round_state([_link(1, "not_supported")], "source_support", rounds_max=2)
    assert (one.round_no, one.flagged_before, one.escalate) == (2, True, False)
    two = round_state(
        [_link(1, "not_supported"), _link(2, "partial")], "source_support", rounds_max=2
    )
    assert two.escalate
    assert two.round_no == 3
    cleared = round_state(
        [_link(1, "not_supported"), _link(2, "supported")], "source_support", rounds_max=2
    )
    assert not cleared.escalate
    other = round_state([_link(1, "not_supported")], "assumption", rounds_max=2)
    assert other.round_no == 1
