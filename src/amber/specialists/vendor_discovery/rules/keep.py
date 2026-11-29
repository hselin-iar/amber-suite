"""Bind candidate evidence to a verified fetch in the current run or snapshot."""

import hmac
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal


@dataclass(frozen=True)
class ReceiptSpan:
    run_id: str
    receipt_id: str
    source_url: str
    retrieved_at: str
    content_hash: str
    span: str


def seal_receipt(span: ReceiptSpan, key: bytes) -> str:
    if not key:
        raise ValueError("A receipt seal key is required")
    material = "|".join((span.receipt_id, span.run_id, span.content_hash))
    return hmac.digest(key, material.encode(), "sha256").hex()


def check_receipt(span: ReceiptSpan, seal: str, key: bytes, *, run_id: str) -> bool:
    return (
        bool(key)
        and span.run_id == run_id
        and all((span.receipt_id, span.source_url, span.retrieved_at, span.content_hash, span.span))
        and hmac.compare_digest(seal_receipt(span, key).encode(), seal.encode())
    )


def apply_keep_rule(
    *,
    seal_valid: bool,
    observed_source: bool,
    directory_only: bool,
    snippet_or_memory: bool,
    name_score: Decimal,
    t_match: Decimal,
) -> Literal["keep", "lead", "drop"]:
    if snippet_or_memory or not seal_valid or not observed_source:
        return "drop"
    if directory_only:
        return "lead"
    return "keep" if name_score >= t_match else "drop"
