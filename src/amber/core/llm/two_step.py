"""Extract-then-format (DOC3-overall §3.7): the default for LOCAL aliases, optional for CLOUD.

Step 1 sends the caller's messages unchanged, with no schema, and gets free text. Step 2 asks the
same alias to restate that text as JSON under the local-safe schema, with thinking off for
llama-server (`chat_template_kwargs`). The full schema is enforced afterwards; a failure gets one
repair turn (PD-16 `limits.private_repairs: 1`) and then `SCHEMA_INVALID`. The gateway runs the
calls; this module only builds the messages.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = [
    "FORMAT_EXTRA_BODY_LOCAL",
    "format_messages",
    "json_schema_format",
    "repair_messages",
    "schema_instruction",
    "unfenced",
]

FORMAT_EXTRA_BODY_LOCAL: Mapping[str, Any] = {"chat_template_kwargs": {"enable_thinking": False}}
"""llama-server request field that turns thinking off for the format step (DOC3-private §P.3.11)."""

_FORMAT_SYSTEM = (
    "You convert notes into JSON. Use only facts stated in the notes. Do not add values that "
    "the notes do not state; use null where the schema allows it. Reply with the JSON object only."
)


def json_schema_format(name: str, schema: Mapping[str, Any]) -> dict[str, Any]:
    """`response_format` for a JSON Schema. `strict` stays off: post-validation is the check."""
    return {
        "type": "json_schema",
        "json_schema": {"name": name, "schema": dict(schema), "strict": False},
    }


def schema_instruction(schema: Mapping[str, Any]) -> dict[str, Any]:
    """The schema as a turn, for a provider that does not honour `response_format: json_schema`."""
    return {
        "role": "user",
        "content": "This reply has no tools: do not call or describe any, and answer from what is "
        "above. Reply with one JSON object only, matching this JSON Schema:\n"
        + json.dumps(schema, sort_keys=True),
    }


def unfenced(text: str | None) -> str | None:
    """The reply without the Markdown code fence, or the words, some endpoints put round JSON.
    Only the wrapping goes: what is left is still validated against the schema."""
    if text is None:
        return None
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if match:
        return match.group(1)
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if 0 <= start < end else text


def format_messages(extracted: str, schema: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": _FORMAT_SYSTEM},
        {
            "role": "user",
            "content": "JSON Schema:\n"
            + json.dumps(schema, sort_keys=True)
            + "\n\nNotes:\n"
            + extracted,
        },
    ]


def repair_messages(
    messages: Sequence[Mapping[str, Any]], bad_output: str | None, errors: Sequence[str]
) -> list[dict[str, Any]]:
    """The one repair turn: the previous exchange plus the validation errors."""
    return [
        *(dict(m) for m in messages),
        {"role": "assistant", "content": bad_output or ""},
        {
            "role": "user",
            "content": "That reply failed validation:\n- "
            + "\n- ".join(errors)
            + "\nReply with the corrected JSON object only.",
        },
    ]
