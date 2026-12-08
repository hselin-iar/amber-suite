"""Answer schemas shared by open-item producers and the control path."""

from typing import Any

from jsonschema import Draft202012Validator, FormatChecker


def answer_schema(reason: str) -> dict[str, Any]:
    fields: dict[str, dict[str, Any]] = {
        "MATERIAL_DEVIATION_RULING": {
            "decision": {
                "type": "string",
                "oneOf": [
                    {"const": "material", "title": "Material deviation"},
                    {"const": "immaterial", "title": "Immaterial deviation"},
                ],
            },
        },
        "EXPIRY_BEFORE_MILESTONE": {"renewed_valid_until": {"type": "string", "format": "date"}},
        "DOCUMENT_MISSING": {"document_id": {"type": "string", "minLength": 1}},
        "DOCUMENT_STALE": {"document_id": {"type": "string", "minLength": 1}},
        "PLUG_BASIS_NEEDED": {
            "amount": {"type": "number", "minimum": 0, "title": "Amount"},
            "currency": {"type": "string", "pattern": "^[A-Z]{3}$", "title": "Currency (ISO code)"},
        },
        "TCS_NOT_SUPPLIED": {"document_id": {"type": "string", "minLength": 1}},
    }
    properties = fields.get(reason)
    if properties is None:
        return {"note": "string"}
    return {
        "type": "object",
        "properties": {**properties, "note": {"type": "string", "title": "Optional note"}},
        "required": list(properties),
        "additionalProperties": False,
    }


def answer_error(schema: dict[str, Any], answer: dict[str, Any]) -> str | None:
    shorthand = {"string", "integer", "number", "boolean", "date"}
    if schema and all(isinstance(v, str) and v in shorthand for v in schema.values()):
        schema = {
            "type": "object",
            "properties": {
                k: {"type": v} if v != "date" else {"type": "string", "format": "date"}
                for k, v in schema.items()
            },
            "minProperties": 1,
            "additionalProperties": False,
        }
    if not schema.get("properties"):
        return None  # Legacy free-text and inferred questions.
    error = next(
        Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(answer),  # pyright: ignore[reportUnknownMemberType]
        None,
    )
    if error is None:
        return None
    field = ".".join(map(str, error.path)) or "answer"
    return f"Invalid {field}: check the required fields and answer types."
