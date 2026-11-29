"""Normalize identity comparisons over observed maker and model strings."""

from base64 import b32encode
from decimal import Decimal
from hashlib import sha256

from rapidfuzz.fuzz import token_set_ratio

from .normalize import normalize_text


def maker_ratio(a: str, b: str) -> Decimal:
    return Decimal(str(token_set_ratio(normalize_text(a), normalize_text(b)))) / 100


def product_id(maker_normalized: str, model_text: str, variant_text: str | None) -> str:
    material = "|".join(
        (maker_normalized, normalize_text(model_text), normalize_text(variant_text or ""))
    )
    return "PRD-" + b32encode(sha256(material.encode()).digest()).decode("ascii")[:12]
