from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from amber.core.contract.tasks.prequal import CriterionTemplate, VendorRef
from amber.specialists.prequal.facts_builder import form_facts
from amber.specialists.prequal.prepass.classify_guess import load_form_families
from amber.specialists.prequal.prepass.runner import run_prepass
from amber.specialists.prequal.rules.criteria import check_criterion
from tests.integration.toy.toy import DOC_A, DOC_B, SCOPE_A, make_context
from tests.unit.prequal.test_criteria import criterion


def test_surety_letter_uses_verified_stated_capacity() -> None:
    text = (
        "Surety Letter\nContractor: Synthetic Test Company\nIssue date: 2026-11-01\n"
        "Issuer role: broker\nSingle project limit: USD 2,000,000\n"
        "Aggregate limit: USD 5,000,000"
    )
    ctx = make_context({}, texts={DOC_A: (SCOPE_A, text)}).ctx
    layouts = load_form_families(Path("config/prequal/form_families"))
    result = run_prepass(ctx, DOC_A, layouts)
    assert result.form_family == "surety_letter"
    rule = criterion(
        CriterionTemplate.bonding_single,
        threshold=Decimal(1_000_000),
        operator=">=",
        unit="USD",
    )
    vendor = VendorRef(company_id="SYN-COMPANY", legal_name="Synthetic Test Company")
    facts, citations = form_facts(ctx, vendor, rule, [result], date(2026, 11, 6))
    assert facts.observed_value == Decimal(2_000_000)
    assert facts.document_date == date(2026, 11, 1)
    assert facts.broker_issued
    assert check_criterion(rule, facts).status == "flagged"
    assert all(item.verified for item in citations)
    wrong = vendor.model_copy(update={"legal_name": "Another Synthetic Company"})
    other, other_citations = form_facts(ctx, wrong, rule, [result], date(2026, 11, 6))
    assert other.observed_value is None
    assert not other_citations


@pytest.mark.parametrize(
    ("header", "body", "field"),
    [
        ("OSHA Form 300A", "Total hours worked: 12000", "hours_worked"),
        (
            "Experience Modification Letter",
            "Rating effective date: 2026-01-01",
            "rating_effective_date",
        ),
        (
            "Experience Rating Worksheet",
            "Rating effective date: 2026-01-01",
            "rating_effective_date",
        ),
        ("Contractor License Record", "License number: SYN-1234", "licence_number"),
        (
            "Contractor Prequalification Questionnaire",
            "Legal company name: Synthetic Test Company",
            "contractor_name",
        ),
    ],
)
def test_form_prepass_anchors_explicit_fields(header: str, body: str, field: str) -> None:
    ctx = make_context({}, texts={DOC_A: (SCOPE_A, f"{header}\n{body}")}).ctx
    layouts = load_form_families(Path("config/prequal/form_families"))
    result = run_prepass(ctx, DOC_A, layouts)
    assert result.form_family is not None
    assert [item.field for item in result.candidates] == [field]


@pytest.mark.parametrize(("second_year", "status"), [(2026, "met"), (2023, "flagged")])
def test_emr_years_require_consecutive_verified_effective_years(
    second_year: int, status: str
) -> None:
    def letter(year: int) -> str:
        return (
            "Experience Modification Letter\nInsured: Synthetic Test Company\n"
            f"Rating effective date: {year}-01-01\nExperience modification factor: 0.95\n"
            "Rating scope: interstate\nRating issuer: NCCI"
        )

    ctx = make_context(
        {}, texts={DOC_A: (SCOPE_A, letter(2025)), DOC_B: (SCOPE_A, letter(second_year))}
    ).ctx
    layouts = load_form_families(Path("config/prequal/form_families"))
    forms = [run_prepass(ctx, doc, layouts) for doc in (DOC_A, DOC_B)]
    rule = criterion(CriterionTemplate.emr_years_present, threshold=2, operator=">=", unit="enum")
    vendor = VendorRef(company_id="SYN-COMPANY", legal_name="Synthetic Test Company")
    facts, citations = form_facts(ctx, vendor, rule, forms, date(2026, 11, 6))
    assert check_criterion(rule, facts).status == status
    assert citations
    assert all(item.verified for item in citations)
