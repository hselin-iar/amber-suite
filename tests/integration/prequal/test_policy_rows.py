from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

from amber.core.contract.tasks.prequal import CriterionTemplate, VendorRef
from amber.core.evidence import DocumentReader
from amber.core.ingest import (
    Cell,
    InMemoryDocumentRepo,
    OriginalStore,
    PageData,
    Provenance,
    TableData,
    Token,
    load_ingest_config,
    register_document,
)
from amber.core.verifier import Verifier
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
        "Workers Compensation and Employers Liability 12/30/2026\n$900,000\n$2,000,000"
    )
    ctx = make_context({}, texts={DOC_A: (SCOPE_A, text)}).ctx
    original_page = ctx.docs.page
    date_box = (100.0, 60.0, 150.0, 70.0)
    gl = (Cell("Commercial General Liability"), Cell("11/05/2026", date_box), Cell("$900,000"))
    wc = (
        Cell("Workers Compensation and Employers Liability"),
        Cell("12/30/2026"),
        Cell("$2,000,000"),
    )
    table = TableData(
        table_id="SYN-POLICIES",
        page_no=1,
        header=(
            Cell("TYPE OF INSURANCE"),
            Cell("POLICY EXP (MM/DD/YYYY)"),
            Cell("EACH OCCURRENCE"),
        ),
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
        assert (policy_date.locator.table_id, policy_date.locator.row) == ("SYN-POLICIES", 1)
        limit, limit_citations = certificate_facts(
            ctx,
            vendor,
            criterion(
                CriterionTemplate.insurance_limit,
                parameter="gl_each_occurrence_usd",
                policy_line="gl",
                threshold=Decimal(1_000_000),
            ),
            [prepass],
            date(2026, 11, 6),
        )
        assert limit.observed_value == Decimal(900_000)
        assert {item.quote for item in limit_citations} == {
            "Synthetic Test Company",
            "Commercial General Liability",
            "$900,000",
        }


def test_policy_expiry_citations_verify_against_original_pdf(tmp_path: Path) -> None:
    path = tmp_path / "certificate.pdf"
    pdf = Canvas(str(path), invariant=1)
    pdf.drawString(42, 794, "Certificate of Liability Insurance")
    pdf.drawString(42, 778, "ACORD 25 (2016/03)")
    pdf.drawString(42, 756, "Insured: Synthetic Test Company")
    for pos in (42, 380, 580):
        pdf.line(pos, 664, pos, 730)
    for pos in (664, 686, 708, 730):
        pdf.line(42, pos, 580, pos)
    for y, label, expiry in (
        (715, "TYPE OF INSURANCE", "POLICY EXP (MM/DD/YYYY)"),
        (693, "Commercial General Liability", "11/05/2026"),
        (671, "Workers Compensation and Employers Liability", "12/30/2026"),
    ):
        pdf.drawString(47, y, label)
        pdf.drawString(385, y, expiry)
    pdf.save()

    originals = OriginalStore(tmp_path / "originals")
    repo = InMemoryDocumentRepo()
    document = register_document(
        repo,
        originals,
        scope_id=SCOPE_A,
        data=path,
        doc_type="vendor_document",
        provenance=Provenance(origin="synthetic", generator_version="prequal-test", seed=7),
    )
    docs = DocumentReader(
        repo, originals, load_ingest_config(), scope_ids={SCOPE_A}, temp_dir=tmp_path
    )
    ctx = replace(make_context({}).ctx, docs=docs, verifier=Verifier(docs))
    prepass = run_prepass(
        ctx, document.document_id, load_form_families(Path("config/prequal/form_families"))
    )
    assert prepass.form_edition == "2016/03", docs.page(document.document_id, 1).text
    assert not prepass.quarantined, prepass
    page = docs.page(document.document_id, 1)
    assert prepass.policy_rows, (
        page.route,
        [[cell.text for cell in table.header] for table in page.tables],
        [[[cell.text for cell in row] for row in table.rows] for table in page.tables],
    )
    assert any(candidate.field == "insured_name" for candidate in prepass.candidates), prepass
    vendor = VendorRef(company_id="SYN-COMPANY", legal_name="Synthetic Test Company")
    rule = criterion(
        CriterionTemplate.insurance_dates,
        operator="not_expired_on",
        policy_line="gl",
        unit="date",
        threshold=None,
    )
    facts, citations = certificate_facts(ctx, vendor, rule, [prepass], date(2026, 11, 6))
    assert facts.expires_on == date(2026, 11, 5)
    assert len(citations) == 3
    assert all(
        citation.verified and citation.document_id == document.document_id for citation in citations
    )
