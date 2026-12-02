from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from amber.core.contract.tasks.prequal import CriterionTemplate, VendorRef
from amber.core.ingest import Cell, PageData, TableData, Token
from amber.specialists.prequal.facts_builder import certificate_facts
from amber.specialists.prequal.prepass.classify_guess import load_form_families
from amber.specialists.prequal.prepass.runner import run_prepass
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context
from tests.unit.prequal.test_criteria import criterion


@pytest.mark.parametrize("case", ["clear", "duplicate", "layered"])
def test_policy_expiration_is_bound_to_the_table_row(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    text = (
        "Certificate of Liability Insurance\nACORD 25 (2016/03)\n"
        "Insured: Synthetic Test Company\nCommercial General Liability 11/05/2026\n"
        "Workers Compensation and Employers Liability 12/30/2026"
    )
    ctx = make_context({}, texts={DOC_A: (SCOPE_A, text)}).ctx
    original_page = ctx.docs.page
    date_box = (100.0, 60.0, 150.0, 70.0)
    gl = (Cell("Commercial General Liability"), Cell("11/05/2026", date_box))
    wc = (Cell("Workers Compensation and Employers Liability"), Cell("12/30/2026"))
    table = TableData(
        table_id="SYN-POLICIES",
        page_no=1,
        header=(Cell("TYPE OF INSURANCE"), Cell("POLICY EXP (MM/DD/YYYY)")),
        rows=(gl, wc, gl) if case == "duplicate" else (gl, wc),
    )

    def page(_reader: object, doc: str, number: int) -> PageData:
        parsed = original_page(doc, number)
        if case == "layered":
            first = text.index("11/05/2026")
            second = text.index("12/30/2026")
            return replace(
                parsed,
                tables=(table,),
                route="text",
                tokens=(
                    Token(0, "11/05/2026", date_box, char_span=(first, first + 10)),
                    Token(1, "12/30/2026", date_box, char_span=(second, second + 10)),
                ),
            )
        return replace(parsed, tables=(table,))

    monkeypatch.setattr(type(ctx.docs), "page", page)
    families = load_form_families(Path("config/prequal/form_families"))
    prepass = run_prepass(ctx, DOC_A, families)
    vendor = VendorRef(company_id="SYN-COMPANY", legal_name="Synthetic Test Company")
    rule = criterion(
        CriterionTemplate.insurance_dates,
        operator="not_expired_on",
        policy_line="gl",
        unit="date",
        threshold=None,
    )
    facts, citations = certificate_facts(ctx, vendor, rule, [prepass], date(2026, 11, 6))
    if case == "layered":
        assert prepass.quarantined
        assert not prepass.policy_rows
        assert not citations
    elif case == "duplicate":
        assert facts.unverified
        assert facts.expires_on is None
        assert not citations
    else:
        assert facts.expires_on == date(2026, 11, 5)
        assert {ev.quote for ev in citations} == {
            "Synthetic Test Company",
            "Commercial General Liability",
            "11/05/2026",
        }
        policy_date = next(ev for ev in citations if ev.quote == "11/05/2026")
        assert policy_date.locator is not None
        assert (policy_date.locator.table_id, policy_date.locator.row) == ("SYN-POLICIES", 0)
