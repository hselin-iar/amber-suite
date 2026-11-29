"""Locators, cite(), quote normalisation, numbers and the DocumentReader (DOC3-overall §3.3)."""

from amber.core.evidence.cite import WEB_QUOTE_MAX_WORDS, cite, evidence_content_hash
from amber.core.evidence.errors import CiteError, EvidenceError, OriginalCorrupted, ScopeViolation
from amber.core.evidence.locator import (
    LocatorError,
    Resolved,
    bbox_union,
    resolve,
    span_to_tokens,
    token_in_bbox,
    tokens_to_span,
)
from amber.core.evidence.normalize import normalize_prose, normalize_quote
from amber.core.evidence.numbers import (
    Locale,
    ParsedNumber,
    cross_check,
    parse_decimal,
    parse_numbers,
)
from amber.core.evidence.reader import DocumentReader
from amber.core.evidence.view import DocumentView

__all__ = [
    "WEB_QUOTE_MAX_WORDS",
    "CiteError",
    "DocumentReader",
    "DocumentView",
    "EvidenceError",
    "Locale",
    "LocatorError",
    "OriginalCorrupted",
    "ParsedNumber",
    "Resolved",
    "ScopeViolation",
    "bbox_union",
    "cite",
    "cross_check",
    "evidence_content_hash",
    "normalize_prose",
    "normalize_quote",
    "parse_decimal",
    "parse_numbers",
    "resolve",
    "span_to_tokens",
    "token_in_bbox",
    "tokens_to_span",
]
