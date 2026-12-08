"""Typed `answer_schema` builders and validators for open-item producers and the control path."""

from __future__ import annotations

import math
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

_SHORTHAND_TYPES = {"string", "integer", "number", "boolean", "date"}


def _pipe_choice(value: str) -> dict[str, Any]:
    parts = [part.strip() for part in value.split("|") if part.strip()]
    if len(parts) == 2 and "null" in parts:
        base = next(part for part in parts if part != "null")
        if base == "date":
            return {"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]}
        if base in _SHORTHAND_TYPES:
            return {"type": [base, "null"]}
    return {
        "type": "string",
        "enum": parts,
        "oneOf": [{"const": part, "title": part.replace("_", " ").capitalize()} for part in parts],
    }


def normalize_answer_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Expand shorthand `{field: type}` schemas into JSON Schema for validation and forms."""
    if not schema or schema.get("properties") is not None:
        return schema
    if all(isinstance(v, str) for v in schema.values()) and all(
        v in _SHORTHAND_TYPES or ("|" in v and len(v.split("|")) >= 2) for v in schema.values()
    ):
        properties: dict[str, Any] = {}
        for k, v in schema.items():
            if v == "date":
                properties[k] = {"type": "string", "format": "date"}
            elif v == "string":
                properties[k] = (
                    {"type": "string", "minLength": 1}
                    if (k == "document_id" or k.endswith("_document_id"))
                    else {"type": "string"}
                )
            elif v in _SHORTHAND_TYPES:
                properties[k] = {"type": v}
            else:
                properties[k] = _pipe_choice(v)
        return {
            "type": "object",
            "properties": properties,
            "minProperties": 1,
            "additionalProperties": False,
        }
    return schema


def answer_schema(reason: str) -> dict[str, Any]:
    specs: dict[str, tuple[dict[str, dict[str, Any]], tuple[str, ...]]] = {
        "MATERIAL_DEVIATION_RULING": (
            {
                "decision": {
                    "type": "string",
                    "title": "Decision",
                    "oneOf": [
                        {"const": "material", "title": "Material deviation"},
                        {"const": "immaterial", "title": "Immaterial deviation"},
                    ],
                },
            },
            ("decision",),
        ),
        "REVIEW_CHALLENGE": (
            {
                "decision": {
                    "type": "string",
                    "title": "Decision",
                    "oneOf": [
                        {"const": "upheld", "title": "The finding holds"},
                        {"const": "rejected", "title": "The finding does not hold"},
                    ],
                },
            },
            ("decision",),
        ),
        "EXPIRY_BEFORE_MILESTONE": (
            {"renewed_valid_until": {"type": "string", "format": "date", "title": "Valid until"}},
            ("renewed_valid_until",),
        ),
        "VALIDITY_EXPIRED": (
            {
                "renewed_valid_until": {
                    "type": "string",
                    "format": "date",
                    "title": "Extended valid-until date",
                },
                "document_id": {
                    "type": "string",
                    "minLength": 1,
                    "title": "Updated quote or extension document",
                },
            },
            (),
        ),
        "DOCUMENT_MISSING": (
            {"document_id": {"type": "string", "minLength": 1, "title": "Document"}},
            ("document_id",),
        ),
        "DOCUMENT_STALE": (
            {"document_id": {"type": "string", "minLength": 1, "title": "Updated document"}},
            ("document_id",),
        ),
        "TCS_NOT_SUPPLIED": (
            {"document_id": {"type": "string", "minLength": 1, "title": "Test certificate"}},
            ("document_id",),
        ),
        "PLUG_BASIS_NEEDED": (
            {
                "amount": {"type": "number", "minimum": 0, "title": "Amount"},
                "currency": {
                    "type": "string",
                    "pattern": "^[A-Z]{3}$",
                    "title": "Currency (ISO code)",
                },
                "unit": {"type": "string", "minLength": 1, "title": "Unit (optional)"},
            },
            ("amount", "currency"),
        ),
        "ALL_SILENT_LINE": (
            {
                "decision": {
                    "type": "string",
                    "title": "Decision",
                    "oneOf": [
                        {"const": "exclude", "title": "Leave out of comparison"},
                        {"const": "plug", "title": "Add plug amount"},
                    ],
                },
                "amount": {"type": "number", "minimum": 0, "title": "Plug amount (if adding)"},
                "currency": {
                    "type": "string",
                    "pattern": "^[A-Z]{3}$",
                    "title": "Currency (ISO code)",
                },
                "unit": {"type": "string", "minLength": 1, "title": "Unit (optional)"},
            },
            ("decision",),
        ),
        "ARITHMETIC_CONFLICT": (
            {
                "amount": {"type": "number", "minimum": 0, "title": "Confirmed amount"},
                "currency": {
                    "type": "string",
                    "pattern": "^[A-Z]{3}$",
                    "title": "Currency (ISO code)",
                },
                "unit": {"type": "string", "minLength": 1, "title": "Unit (optional)"},
            },
            ("amount",),
        ),
        "EXPOSURE_UNQUANTIFIED": (
            {
                "decision": {
                    "type": "string",
                    "title": "Escalation basis",
                    "oneOf": [
                        {"const": "fixed_price", "title": "Fixed price confirmed"},
                        {"const": "capped", "title": "Escalation capped"},
                        {"const": "unquantified", "title": "Carry unquantified risk"},
                    ],
                },
                "cap_amount": {
                    "type": "number",
                    "minimum": 0,
                    "title": "Cap amount or percentage (optional)",
                },
                "unit": {"type": "string", "minLength": 1, "title": "Currency or % (optional)"},
            },
            ("decision",),
        ),
        "ADDENDA_UNRECONCILED": (
            {
                "decision": {
                    "type": "string",
                    "title": "Addenda status",
                    "oneOf": [
                        {"const": "reconciled", "title": "Addenda acknowledged and reconciled"},
                        {"const": "excluded", "title": "Exclude bid for missing addendum"},
                    ],
                },
                "document_id": {
                    "type": "string",
                    "minLength": 1,
                    "title": "Addendum document (optional)",
                },
            },
            ("decision",),
        ),
        "TERMS_RESTRICTED": (
            {
                "proxy_series": {
                    "type": "string",
                    "minLength": 1,
                    "title": "Proxy index series",
                },
            },
            ("proxy_series",),
        ),
    }
    spec = specs.get(reason)
    if spec is None:
        return {"note": "string"}
    properties, required = spec
    out: dict[str, Any] = {
        "type": "object",
        "properties": {**properties, "note": {"type": "string", "title": "Optional note"}},
        "required": list(required),
        "additionalProperties": False,
    }
    if not required:
        out["minProperties"] = 1
    return out


def answer_error(schema: dict[str, Any], answer: dict[str, Any]) -> str | None:
    if not answer:
        return "Write an answer first: it was empty."
    for key, val in answer.items():
        if isinstance(val, float) and not math.isfinite(val):
            return f"Invalid {key}: number must be finite."
        if isinstance(val, str) and not val.strip():
            return f"Invalid {key}: value cannot be blank."
    normalized = normalize_answer_schema(schema)
    if not normalized.get("properties"):
        return None  # Legacy free-text and inferred questions.
    error = next(
        Draft202012Validator(normalized, format_checker=FormatChecker()).iter_errors(answer),  # pyright: ignore[reportUnknownMemberType]
        None,
    )
    if error is None:
        return None
    field = ".".join(map(str, error.path)) or "answer"
    return f"Invalid {field}: check the required fields and answer types."
