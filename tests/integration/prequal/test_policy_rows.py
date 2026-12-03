from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

from amber.core.contract.tasks.prequal import CriterionStatus, CriterionTemplate, VendorRef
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
from amber.specialists.prequal.facts_builder import certificate_facts, coverage_candidates
from amber.specialists.prequal.pipeline import SavedCriterionEvaluation, recheck_saved_evaluations
from amber.specialists.prequal.prepass.classify_guess import load_form_families
from amber.specialists.prequal.prepass.runner import run_prepass
from amber.specialists.prequal.rules.criteria import check_criterion
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context
from tests.unit.prequal.test_criteria import criterion


@pytest.mark.parametrize("case", ["clear", "unclear_ai", "duplicate", "layered"])
def test_policy_expiration_is_bound_to_the_table_row(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    text = (
        "Certificate of Liability Insurance\nACORD 25 (2016/03)\n"
        "Insured: Synthetic Test Company\nCommercial General Liability 11/05/2026\n"
        "Workers Compensation and Employers Liability 12/30/2026\n$900,000\n$2,000,000\nY\n?"
    )
    ctx = make_context({}, texts={DOC_A: (SCOPE_A, text)}).ctx
    original_page = ctx.docs.page
    date_box = (100.0, 60.0, 150.0, 70.0)
    gl = (
        Cell("Commercial General Liability"),
        Cell("11/05/2026", date_box),
        Cell("$900,000"),
        Cell("?" if case == "unclear_ai" else "Y"),
    )
    wc = (
        Cell("Workers Compensation and Employers Liability"),
        Cell("12/30/2026"),
        Cell("$2,000,000"),
        Cell("Y"),
    )
    table = TableData(
        table_id="SYN-POLICIES",
        page_no=1,
        header=(
            Cell("TYPE OF INSURANCE"),
            Cell("POLICY EXP (MM/DD/YYYY)"),
            Cell("EACH OCCURRENCE"),
            Cell("ADDL INSR"),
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
    additional_insured = criterion(
        CriterionTemplate.additional_insured,
        parameter="insurance.require_ai_endorsement",
        policy_line="gl",
        operator="present",
        unit="enum",
        threshold=True,
    )
    ai_facts, ai_citations = certificate_facts(
        ctx, vendor, additional_insured, [prepass], date(2026, 11, 6)
    )
    expected_ai_status = {
        "clear": CriterionStatus.flagged,
        "unclear_ai": CriterionStatus.unknown,
        "duplicate": CriterionStatus.unverified,
        "layered": CriterionStatus.unknown,
    }
    assert check_criterion(additional_insured, ai_facts).status == expected_ai_status[case]
    if case == "clear":
        assert ai_facts.observed_value == "claimed on certificate"
        assert {item.quote for item in ai_citations} == {
            "Synthetic Test Company",
            "Commercial General Liability",
            "Y",
        }
        assert all(item.verified for item in ai_citations)
    else:
        assert not ai_citations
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


@pytest.mark.parametrize("edition", ["2016/03", "2025/12"])
def test_policy_citations_verify_against_original_pdf(tmp_path: Path, edition: str) -> None:
    path = tmp_path / "certificate.pdf"
    pdf = Canvas(str(path), invariant=1)
    pdf.drawString(42, 794, "Certificate of Liability Insurance")
    pdf.drawString(42, 778, f"ACORD 25 ({edition})")
    pdf.drawString(42, 756, "Insured: Synthetic Test Company")
    for pos in (42, 293, 445, 505, 590):
        pdf.line(pos, 664, pos, 730)
    for pos in (664, 686, 708, 730):
        pdf.line(42, pos, 590, pos)
    pdf.setFont("Helvetica", 10)
    for y, label, expiry, ai, basis in (
        (715, "TYPE OF INSURANCE", "POLICY EXP (MM/DD/YYYY)", "ADDL INSR", "COVERAGE BASIS"),
        (693, "Commercial General Liability", "11/05/2026", "Y", "Claims-made"),
        (671, "Workers Compensation and Employers Liability", "12/30/2026", "", "Occurrence"),
    ):
        pdf.drawString(47, y, label)
        pdf.drawString(297, y, expiry)
        pdf.drawString(449, y, ai)
        pdf.setFont("Helvetica", 8)
        pdf.drawString(508, y, basis)
        pdf.setFont("Helvetica", 10)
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
    assert prepass.form_edition == edition, docs.page(document.document_id, 1).text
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
    required = criterion(
        CriterionTemplate.additional_insured,
        parameter="insurance.require_ai_endorsement",
        policy_line="gl",
        operator="present",
        unit="enum",
        threshold=True,
    )
    day = date(2026, 11, 6)
    marked, evidence = certificate_facts(ctx, vendor, required, [prepass], day)
    assert check_criterion(required, marked).status == CriterionStatus.flagged
    assert all(item.verified and item.document_id == document.document_id for item in evidence)
    cell = next(item for item in evidence if item.quote == "Y")
    assert cell.locator is not None
    assert (cell.locator.row, cell.locator.col) == (1, 3)
    candidates = coverage_candidates(ctx, vendor, prepass)
    assert len(candidates) == 1, [
        ([cell.text for cell in table.header], [[cell.text for cell in row] for row in table.rows])
        for table in page.tables
    ]
    (coverage,) = candidates
    assert coverage.policy_line == "gl"
    assert coverage.trigger.verified
    assert coverage.trigger.quote == "Claims-made"
    assert coverage.trigger.locator is not None
    assert (coverage.trigger.locator.row, coverage.trigger.locator.col) == (1, 4)

    unsigned = required.model_copy(update={"threshold": None})
    unknown, evidence = certificate_facts(ctx, vendor, unsigned, [prepass], day)
    assert check_criterion(unsigned, unknown).status == CriterionStatus.unknown
    assert not evidence


@pytest.mark.parametrize(
    "case",
    [
        "matching",
        "wrong_holder",
        "wrong_policy",
        "expired",
        "conditional",
        "matched_contract",
        "wrong_project_contract",
        "unsigned_contract",
    ],
)
def test_named_endorsement_requires_matching_policy_holder_and_dates(
    tmp_path: Path, case: str
) -> None:
    certificate_path = tmp_path / "certificate.pdf"
    certificate = Canvas(str(certificate_path), invariant=1)
    for y, text in (
        (794, "Certificate of Liability Insurance"),
        (778, "ACORD 25 (2016/03)"),
        (756, "Insured: Synthetic Test Company"),
        (742, "Certificate Holder: Synthetic Project Owner"),
    ):
        certificate.drawString(42, y, text)
    columns = (42, 235, 344, 490, 590)
    for x in columns:
        certificate.line(x, 680, x, 726)
    for y in (680, 703, 726):
        certificate.line(42, y, 590, y)
    certificate.setFont("Helvetica", 10)
    for y, items in (
        (711, ("TYPE OF INSURANCE", "POLICY NUMBER", "POLICY EXP (MM/DD/YYYY)", "ADDL INSR")),
        (688, ("Commercial General Liability", "SYN-GL-100", "12/31/2026", "Y")),
    ):
        for x, text in zip(columns[:-1], items, strict=True):
            certificate.drawString(x + 4, y, text)
    certificate.save()

    endorsement_path = tmp_path / "endorsement.pdf"
    endorsement = Canvas(str(endorsement_path), invariant=1)
    holder = "Synthetic Other Owner" if case == "wrong_holder" else "Synthetic Project Owner"
    policy = "SYN-GL-200" if case == "wrong_policy" else "SYN-GL-100"
    expires = "2026-10-31" if case == "expired" else "2026-11-30"
    lines = [
        "Additional Insured Endorsement",
        "Named Insured: Synthetic Test Company",
        f"Policy Number: {policy}",
        "Type of Insurance: Commercial General Liability",
        f"Additional Insured: {holder}",
        "Effective Date: 2026-01-01",
        f"Expiration Date: {expires}",
        "The person or organization listed above is included as an additional insured.",
    ]
    if case == "conditional" or case.endswith("_contract"):
        lines.append("Coverage applies only when a written contract is in effect.")
    for index, line in enumerate(lines):
        endorsement.drawString(42, 794 - index * 16, line)
    endorsement.save()

    paths = [certificate_path, endorsement_path]
    if case.endswith("_contract"):
        path = tmp_path / "contract.pdf"
        contract = Canvas(str(path), invariant=1)
        lines = [
            "Executed Project Contract",
            "Project ID: P-9" if case == "wrong_project_contract" else "Project ID: P-1",
            "Contractor: Synthetic Test Company",
            "Project Owner: Synthetic Project Owner",
            "Effective Date: 2026-02-01",
            "Expiration Date: 2026-11-25",
            "Contractor Signature: /s/ Synthetic Test Company Representative",
        ]
        if case != "unsigned_contract":
            lines.append("Owner Signature: /s/ Synthetic Project Owner Representative")
        for index, line in enumerate(lines):
            contract.drawString(42, 794 - index * 16, line)
        contract.save()
        paths.append(path)

    originals = OriginalStore(tmp_path / "originals")
    repo = InMemoryDocumentRepo()
    documents = [
        register_document(
            repo,
            originals,
            scope_id=SCOPE_A,
            data=path,
            doc_type="vendor_document",
            provenance=Provenance(origin="synthetic", generator_version="prequal-test", seed=8),
        )
        for path in paths
    ]
    docs = DocumentReader(
        repo, originals, load_ingest_config(), scope_ids={SCOPE_A}, temp_dir=tmp_path
    )
    ctx = replace(make_context({}).ctx, docs=docs, verifier=Verifier(docs))
    layouts = load_form_families(Path("config/prequal/form_families"))
    prepasses = [run_prepass(ctx, document.document_id, layouts) for document in documents]
    vendor = VendorRef(company_id="SYN-COMPANY", legal_name="Synthetic Test Company")
    rule = criterion(
        CriterionTemplate.additional_insured,
        parameter="insurance.require_ai_endorsement",
        policy_line="gl",
        operator="present",
        unit="enum",
        threshold=True,
    )
    facts, evidence = certificate_facts(ctx, vendor, rule, prepasses, date(2026, 11, 6))
    evaluation = check_criterion(rule, facts)
    assert all(item.verified for item in evidence)
    if case in {"matching", "matched_contract"}:
        assert evaluation.status == CriterionStatus.met
        assert facts.has_endorsement
        assert facts.expires_on == date(2026, 11, 25 if case == "matched_contract" else 30)
        assert {item.document_id for item in evidence} == {doc.document_id for doc in documents}
        (renewal,) = recheck_saved_evaluations(
            [SavedCriterionEvaluation(criterion=rule, facts=facts, previous=evaluation)],
            date(2026, 12, 1),
        )
        assert renewal.status == CriterionStatus.flagged
        assert facts.document_date is not None
        (before_effective,) = recheck_saved_evaluations(
            [SavedCriterionEvaluation(criterion=rule, facts=facts, previous=evaluation)],
            date(2025, 12, 31),
        )
        assert date(2025, 12, 31) < facts.document_date
        assert before_effective.status == CriterionStatus.flagged
        assert before_effective.observed_value == "endorsement outside its effective dates"
    elif case in {"conditional", "wrong_project_contract", "unsigned_contract"}:
        assert evaluation.status == CriterionStatus.flagged
        assert not facts.has_endorsement
        assert facts.observed_value == "named endorsement has an unresolved condition"
        assert any(
            item.document_id == documents[1].document_id and "written contract" in item.quote
            for item in evidence
        )
    else:
        assert evaluation.status == CriterionStatus.flagged
        assert not facts.has_endorsement
        assert {item.document_id for item in evidence} == {documents[0].document_id}


@pytest.mark.parametrize("edition", ["2016/03", "2025/12"])
def test_generated_insurance_summary_anchors(tmp_path: Path, edition: str) -> None:
    path = tmp_path / "summary.pdf"
    pdf = Canvas(str(path), invariant=1)
    lines = (
        "Certificate of Insurance Summary",
        f"Certificate Edition : {edition}",
        "Producer : Synthetic Brokerage LLC",
        "Named Insured : Synthetic Test Company",
        "General Liability : Claims-Made $2,000,000, exp 2027-12-31",
        "Umbrella Liability : $5,000,000 aggregate, exp 2027-12-31",
        "Workers Compensation : Active Statutory, exp 2027-12-31",
    )
    for index, line in enumerate(lines):
        pdf.drawString(42, 794 - index * 16, line)
    pdf.save()
    originals = OriginalStore(tmp_path / "originals")
    repo = InMemoryDocumentRepo()
    doc = register_document(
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
        ctx, doc.document_id, load_form_families(Path("config/prequal/form_families"))
    )
    assert prepass.form_edition == edition
    assert {row.policy_line for row in prepass.policy_rows} == {"gl", "umbrella", "wc_el"}
    gl = next(row for row in prepass.policy_rows if row.policy_line == "gl")
    assert not gl.limits  # The summary does not identify the kind of GL limit.
    rule = criterion(
        CriterionTemplate.insurance_dates,
        operator="not_expired_on",
        policy_line="gl",
        unit="date",
        threshold=None,
    )
    vendor = VendorRef(company_id="SYN-COMPANY", legal_name="Synthetic Test Company")
    facts, citations = certificate_facts(ctx, vendor, rule, [prepass], date(2026, 11, 6))
    assert facts.expires_on == date(2027, 12, 31)
    assert all(item.verified for item in citations)
    assert {item.quote for item in citations} == {
        "Synthetic Test Company",
        "General Liability",
        "2027-12-31",
    }
    (coverage,) = coverage_candidates(ctx, vendor, prepass)
    assert coverage.trigger.quote == "Claims-Made"
