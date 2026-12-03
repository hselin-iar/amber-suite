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
    fields: dict[str, FieldCandidate] = {}
    for line in lines[1:-1]:
        match = _FIELD.fullmatch(line[0].rstrip())
        if match is None:
            return None
        key = _LABELS.get(match[1].strip().casefold())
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
    grant = lines[-1]
    fields["grant"] = FieldCandidate(
        field="additional_insured",
        raw_text=grant[0].rstrip(),
        document_id=document_id,
        locator=Locator(
            page=page.page_no,
            bbox=None,
            char_span=(grant.start(), grant.start() + len(grant[0].rstrip())),
        ),
        method="anchor",
        score=Decimal(1),
    )
    if condition is not None:
        text = condition[0].rstrip()
        fields["condition"] = FieldCandidate(
            field="endorsement_condition",
            raw_text=text,
            document_id=document_id,
            locator=Locator(
                page=page.page_no,
                bbox=None,
                char_span=(condition.start(), condition.start() + len(text)),
            ),
            method="anchor",
            score=Decimal(1),
        )
    return NamedEndorsement.model_validate(fields)
