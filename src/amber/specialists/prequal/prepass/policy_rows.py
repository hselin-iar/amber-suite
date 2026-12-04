"""Read policy facts from recognized certificate tables."""

import re
from decimal import Decimal
from typing import Literal

from pydantic import Field

from amber.core.contract import Locator, StrictModel
from amber.core.ingest import Cell, PageData, TableData
from amber.specialists.prequal.prepass.anchors import FieldCandidate

type PolicyLine = Literal["gl", "auto", "umbrella", "excess", "wc_el"]

_POLICY_LABELS: dict[str, PolicyLine] = {
    "commercial general liability": "gl",
    "automobile liability": "auto",
    "umbrella liability": "umbrella",
    "umbrella liab": "umbrella",
    "excess liability": "excess",
    "excess liab": "excess",
    "workers compensation and employers liability": "wc_el",
}
_DATE_HEADERS = {
    "policy exp",
    "policy expiration",
    "policy exp mm dd yyyy",
    "policy expiration mm dd yyyy",
}
_POLICY_NUMBER_HEADERS = {"policy number", "policy no"}
_ADDITIONAL_INSURED_HEADERS = {"addl insr", "additional insured"}
_AGGREGATE_HEADERS = {"aggregate applies per", "general aggregate limit applies per"}
_COVERAGE_HEADERS = {"coverage basis", "basis of coverage", "policy trigger"}


_LIMIT_COLUMNS = {
    "gl": {
        "each occurrence": "gl_each_occurrence_usd",
        "general aggregate": "gl_aggregate_usd",
    },
    "umbrella": {"each occurrence": "umbrella_usd"},
    "wc_el": {"e l each accident": "el_each_accident_usd"},
}


class PolicyRow(StrictModel):
    policy_line: PolicyLine
    label: FieldCandidate
    expiration: FieldCandidate
    date_format: str | None
    number: FieldCandidate | None = None
    limits: dict[str, FieldCandidate] = Field(default_factory=dict[str, FieldCandidate])
    additional_insured: FieldCandidate | None = None
    coverage_trigger: FieldCandidate | None = None
    per_project_aggregate: FieldCandidate | None = None


def _label(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.casefold()).split())


def insurance_line(text: str) -> PolicyLine | None:
    return _POLICY_LABELS.get(_label(text))


def _candidate(
    document_id: str,
    table: TableData,
    index: int,
    column: int,
    field: str,
    cell: Cell,
    line: str,
) -> FieldCandidate:
    return FieldCandidate(
        field=field,
        raw_text=cell.text,
        document_id=document_id,
        locator=Locator(
            page=table.page_no,
            bbox=cell.bbox,
            table_id=table.table_id,
            row=index + 1,
            col=column + 1,
        ),
        method="table",
        score=Decimal(1),
        form_family="coi_liability_cert",
        row_label=line,
    )


def policy_rows(document_id: str, table: TableData) -> tuple[PolicyRow, ...]:
    header = [_label(cell.text) for cell in table.header]
    labels = [i for i, name in enumerate(header) if name == "type of insurance"]
    expirations = [i for i, name in enumerate(header) if name in _DATE_HEADERS]
    numbers = [i for i, name in enumerate(header) if name in _POLICY_NUMBER_HEADERS]
    ai_columns = [i for i, name in enumerate(header) if name in _ADDITIONAL_INSURED_HEADERS]
    aggregate_columns = [i for i, name in enumerate(header) if name in _AGGREGATE_HEADERS]
    coverage_columns = [i for i, name in enumerate(header) if name in _COVERAGE_HEADERS]
    if len(labels) != 1 or len(expirations) != 1:
        return ()
    label_col, expiration_col = labels[0], expirations[0]
    date_format = "MM/DD/YYYY" if header[expiration_col].endswith("mm dd yyyy") else None
    found: list[PolicyRow] = []
    for index, row in enumerate(table.rows):
        if len(row) != len(header):
            continue
        label, expiration = row[label_col], row[expiration_col]
        if label.data_class is not None or expiration.data_class is not None:
            continue
        line = insurance_line(label.text)
        if line is None:
            continue
        relevant = _LIMIT_COLUMNS.get(line, {})
        limits = {
            field: _candidate(document_id, table, index, column, field, row[column], line)
            for column, name in enumerate(header)
            if (field := relevant.get(name)) is not None
            and header.count(name) == 1
            and row[column].text.strip()
            and row[column].data_class is None
        }
        number = None
        if len(numbers) == 1:
            column = numbers[0]
            cell = row[column]
            if cell.data_class is None and cell.text.strip():
                number = _candidate(document_id, table, index, column, "policy_number", cell, line)
        additional_insured = None
        if len(ai_columns) == 1:
            column = ai_columns[0]
            cell = row[column]
            if cell.data_class is None and _label(cell.text) in {"y", "yes"}:
                additional_insured = _candidate(
                    document_id, table, index, column, "additional_insured", cell, line
                )
        coverage_trigger = None
        if len(coverage_columns) == 1:
            column = coverage_columns[0]
            cell = row[column]
            if cell.data_class is None and _label(cell.text) == "claims made":
                coverage_trigger = _candidate(
                    document_id, table, index, column, "coverage_trigger", cell, line
                )
        per_project_aggregate = None
        if line == "gl" and len(aggregate_columns) == 1:
            column = aggregate_columns[0]
            cell = row[column]
            if cell.data_class is None and _label(cell.text) in {"project", "per project"}:
                per_project_aggregate = _candidate(
                    document_id, table, index, column, "aggregate_scope", cell, line
                )
        found.append(
            PolicyRow(
                policy_line=line,
                label=_candidate(document_id, table, index, label_col, "policy_line", label, line),
                expiration=_candidate(
                    document_id, table, index, expiration_col, "policy_expiration", expiration, line
                ),
                date_format=date_format,
                number=number,
                limits=limits,
                additional_insured=additional_insured,
                coverage_trigger=coverage_trigger,
                per_project_aggregate=per_project_aggregate,
            )
        )
    return tuple(found)


_SUMMARY_LINES: dict[str, PolicyLine] = {
    "general liability": "gl",
    "automobile liability": "auto",
    "umbrella liability": "umbrella",
    "excess liability": "excess",
    "workers compensation": "wc_el",
}
_SUMMARY_ROW = re.compile(r"^[ \t]*(?P<label>[A-Za-z ]+?)[ \t]*:[ \t]*(?P<details>[^\r\n]+)", re.M)
_SUMMARY_EXPIRY = re.compile(r"\bexp[ \t]+(?P<date>\d{4}-\d{2}-\d{2})[ \t]*$", re.I)
_SUMMARY_TRIGGER = re.compile(r"(?<!\w)Claims-Made(?![\w-])", re.I)


def _summary_field(
    document_id: str, page: PageData, field: str, span: tuple[int, int], line: PolicyLine
) -> FieldCandidate:
    return FieldCandidate(
        field=field,
        raw_text=page.text[span[0] : span[1]],
        document_id=document_id,
        locator=Locator(page=page.page_no, bbox=None, char_span=span),
        method="anchor",
        score=Decimal(1),
        form_family="coi_liability_cert",
        row_label=line,
    )


def summary_policy_rows(document_id: str, page: PageData) -> tuple[PolicyRow, ...]:
    if (
        page.route != "text"
        or page.text.split("\n", 1)[0].strip().casefold() != "certificate of insurance summary"
    ):
        return ()
    rows: list[PolicyRow] = []
    for match in _SUMMARY_ROW.finditer(page.text):
        line = _SUMMARY_LINES.get(_label(match["label"]))
        expires = _SUMMARY_EXPIRY.search(page.text, match.start("details"), match.end("details"))
        if line is None or expires is None:
            continue
        trigger = _SUMMARY_TRIGGER.search(page.text, match.start("details"), expires.start())
        rows.append(
            PolicyRow(
                policy_line=line,
                label=_summary_field(document_id, page, "policy_line", match.span("label"), line),
                expiration=_summary_field(
                    document_id, page, "policy_expiration", expires.span("date"), line
                ),
                date_format="YYYY-MM-DD",
                coverage_trigger=_summary_field(
                    document_id, page, "coverage_trigger", trigger.span(), line
                )
                if trigger
                else None,
            )
        )
    return tuple(rows)
