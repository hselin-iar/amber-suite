"""Locate explicit scheduled additional-insured terms on a standalone endorsement."""

import re
from decimal import Decimal

from amber.core.contract import Locator, StrictModel
from amber.core.ingest import PageData
from amber.specialists.prequal.prepass.anchors import FieldCandidate

_TITLE = "additional insured endorsement"
_GRANT = "the person or organization listed above is included as an additional insured."
_LABELS = {
    "named insured": "insured",
    "policy number": "policy_number",
    "type of insurance": "policy_type",
    "additional insured": "holder",
    "effective date": "effective",
    "expiration date": "expiration",
}
_CONDITION = re.compile(r"coverage applies only when \S.+[.]", re.I)
_FIELD = re.compile(r"([^:\r\n]+):[ \t]*(\S(?:[^\r\n]*\S)?)")


class NamedEndorsement(StrictModel):
    insured: FieldCandidate
    policy_number: FieldCandidate
    policy_type: FieldCandidate
    holder: FieldCandidate
    effective: FieldCandidate
    expiration: FieldCandidate
    grant: FieldCandidate
    condition: FieldCandidate | None = None


def named_endorsement(document_id: str, page: PageData) -> NamedEndorsement | None:
    if page.route != "text":
        return None
    lines = list(re.finditer(r"\S[^\r\n]*", page.text))
    condition = (
        lines.pop()
        if len(lines) == len(_LABELS) + 3 and _CONDITION.fullmatch(lines[-1][0].rstrip())
        else None
    )
    if (
        len(lines) != len(_LABELS) + 2
        or lines[0][0].strip().casefold() != _TITLE
        or lines[-1][0].strip().casefold() != _GRANT
    ):
        return None
    fields = _labelled_fields(document_id, page, lines[1:-1], _LABELS)
    if fields is None:
        return None
    grant = lines[-1]
    fields["grant"] = _text_field(document_id, page, "additional_insured", grant)
    if condition is not None:
        fields["condition"] = _text_field(document_id, page, "endorsement_condition", condition)
    return NamedEndorsement.model_validate(fields)


def _text_field(
    document_id: str, page: PageData, field: str, match: re.Match[str]
) -> FieldCandidate:
    text = match[0].rstrip()
    return FieldCandidate(
        field=field,
        raw_text=text,
        document_id=document_id,
        locator=Locator(
            page=page.page_no, bbox=None, char_span=(match.start(), match.start() + len(text))
        ),
        method="anchor",
        score=Decimal(1),
    )


def _labelled_fields(
    document_id: str, page: PageData, lines: list[re.Match[str]], labels: dict[str, str]
) -> dict[str, FieldCandidate] | None:
    fields: dict[str, FieldCandidate] = {}
    for line in lines:
        match = _FIELD.fullmatch(line[0].rstrip())
        if match is None:
            return None
        key = labels.get(match[1].strip().casefold())
        if key is None or key in fields:
            return None
        start, end = match.span(2)
        fields[key] = FieldCandidate(
            field=key,
            raw_text=match[2],
            document_id=document_id,
            locator=Locator(
                page=page.page_no, bbox=None, char_span=(line.start() + start, line.start() + end)
            ),
            method="anchor",
            score=Decimal(1),
        )
    return fields


_CONTRACT_LABELS = {
    "project id": "project_id",
    "contractor": "contractor",
    "project owner": "owner",
    "effective date": "effective",
    "expiration date": "expiration",
    "contractor signature": "contractor_signature",
    "owner signature": "owner_signature",
}


class ExecutedProjectContract(StrictModel):
    project_id: FieldCandidate
    contractor: FieldCandidate
    owner: FieldCandidate
    effective: FieldCandidate
    expiration: FieldCandidate
    contractor_signature: FieldCandidate
    owner_signature: FieldCandidate

    def fields(self) -> tuple[FieldCandidate, ...]:
        return (
            self.project_id,
            self.contractor,
            self.owner,
            self.effective,
            self.expiration,
            self.contractor_signature,
            self.owner_signature,
        )


def executed_project_contract(document_id: str, page: PageData) -> ExecutedProjectContract | None:
    if page.route != "text":
        return None
    lines = list(re.finditer(r"\S[^\r\n]*", page.text))
    if (
        len(lines) != len(_CONTRACT_LABELS) + 1
        or lines[0][0].strip().casefold() != "executed project contract"
    ):
        return None
    fields = _labelled_fields(document_id, page, lines[1:], _CONTRACT_LABELS)
    if fields is None:
        return None
    contract = ExecutedProjectContract.model_validate(fields)
    for signature in (contract.contractor_signature, contract.owner_signature):
        if re.fullmatch(r"/s/[ \t]+[A-Za-z][A-Za-z .'-]*", signature.raw_text, re.I) is None:
            return None
    return contract
