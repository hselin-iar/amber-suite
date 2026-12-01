"""Neutral drafts for document requests."""

import re

FORBIDDEN_TERMS = (
    "approved",
    "qualified",
    "disqualified",
    "eligible",
    "licensed",
    "insured",
    "debarred",
    "certified",
    "compliant",
    "guaranteed",
    "recommended",
    "preferred",
    "best",
    "pass",
    "fail",
    "equivalent",
    "awarded",
    "accepted",
)
_FORBIDDEN = re.compile(r"\b(?:" + "|".join(FORBIDDEN_TERMS) + r")\b", re.IGNORECASE)


def lint_neutral(text: str) -> list[str]:
    return [match.group().lower() for match in _FORBIDDEN.finditer(text)]


def document_request(company_id: str, document: str) -> str:
    question = f"Request {document} from {company_id}?"
    if lint_neutral(question):
        return f"Request the document listed in this item from {company_id}?"
    return question
