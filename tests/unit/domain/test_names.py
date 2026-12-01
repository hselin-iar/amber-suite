from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from amber.core.domain import (
    load_legal_suffixes,
    name_match,
    normalise_company_name,
    split_name,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Acme Holdings, LLC", "acme holdings"),
        ("ACME  Holdings L.L.C.", "acme holdings"),
        ("Smith & Sons, Inc.", "smith and sons"),
        ("\uff33mith \uff06 Sons Ltd", "smith and sons"),
        ("Joe's Electric Co.", "joes electric"),
        ("Foo-Bar Corp", "foo bar"),
        ("Inc", "inc"),
        ("", ""),
    ],
)
def test_normalise(raw: str, expected: str) -> None:
    assert normalise_company_name(raw) == expected


def test_our_table_takes_precedence_over_cleanco() -> None:
    rows = load_legal_suffixes()
    assert rows.version
    assert all(r.basis for r in rows.rows)
    assert normalise_company_name("Acme l l c") == "acme"


def test_name_match_scores() -> None:
    m = name_match("Acme Electric, LLC", "ACME ELECTRIC Inc.")
    assert m.score == Decimal("1.00")
    assert m.basis == "name"
    assert m.normalised_a == m.normalised_b == "acme electric"
    low = name_match("Acme Electric", "Zeta Plumbing")
    assert low.score < Decimal("0.5")
    assert Decimal(low.score).as_tuple().exponent == -2


def test_split_name_basic() -> None:
    p = split_name("The Acme-Tech Corp.")
    assert p.core == "acme-tech"
    assert p.legal_form == "corp"
    assert p.aliases == ()
    assert p.normaliser_version == load_legal_suffixes().version


def test_split_name_dba() -> None:
    for raw in [
        "Acme Electric LLC d/b/a Bright Sparks Inc",
        "Acme Electric LLC dba Bright Sparks Inc",
        "Acme Electric LLC D.B.A. Bright Sparks Inc",
        "Acme Electric LLC t/a Bright Sparks Inc",
    ]:
        p = split_name(raw)
        assert p.core == "acme electric", raw
        assert p.legal_form == "llc", raw
        assert p.aliases == ("bright sparks",), raw


def test_split_name_no_legal_form() -> None:
    p = split_name("Acme & Co Services")
    assert p.legal_form is None
    assert p.core == "acme and co services"


@given(st.text(max_size=40))
def test_normalise_is_idempotent_and_total(raw: str) -> None:
    once = normalise_company_name(raw)
    assert normalise_company_name(once) == once
    assert name_match(raw, raw).score in (Decimal("1.00"), Decimal("0.00"))
