"""Deterministic IDs (DOC3-overall §3.2; L-1; ruling R4).

Each ID is sha256 over canonical JSON (sorted keys, no whitespace), truncated to 26 base32
characters and prefixed. A verdict, status, band or evidence id never enters `subject_key`.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any, Final

from pydantic import BaseModel
from pydantic_core import to_jsonable_python

__all__ = [
    "PREFIXES",
    "canonical_json",
    "digest26",
    "evidence_id",
    "finding_id",
    "result_id",
    "subject_key",
    "system_document_id",
    "web_document_id",
]

PREFIXES: Final = {
    "finding": "F-",
    "subject": "SK-",
    "result": "R-",
    "evidence": "E-",
    "web": "WEB-",
    "system": "SYS-",
}


def canonical_json(value: Any) -> str:
    """Sorted keys, no whitespace; models, Decimals and dates in their JSON form."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(
        to_jsonable_python(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def digest26(value: Any) -> str:
    """First 26 base32 characters of sha256(canonical_json(value))."""
    raw = hashlib.sha256(canonical_json(value).encode("utf-8")).digest()
    return base64.b32encode(raw).decode("ascii")[:26]


def finding_id(type: str, subject_ids: Mapping[str, Any], evidence_ids: Iterable[str]) -> str:
    """F-<26> = h(type, subject_ids, evidence_ids); evidence order does not matter."""
    payload = {"type": type, "subject_ids": subject_ids, "evidence_ids": sorted(evidence_ids)}
    return PREFIXES["finding"] + digest26(payload)


def subject_key(subject_family: str, subject_ids: Mapping[str, Any]) -> str:
    """SK-<26> = h(subject_family, subject_ids): outcome-free and stable across runs (R4)."""
    return PREFIXES["subject"] + digest26(
        {"subject_family": subject_family, "subject_ids": subject_ids}
    )


def result_id(payload: Any, inputs: Any) -> str:
    """R-<26> = h(payload, inputs)."""
    return PREFIXES["result"] + digest26({"payload": payload, "inputs": inputs})


def evidence_id(content: Any) -> str:
    """E-<26> = h(content)."""
    return PREFIXES["evidence"] + digest26(content)


def web_document_id(content: Any) -> str:
    """WEB-<26> document id, minted by the coordinator for a fetched page."""
    return PREFIXES["web"] + digest26(content)


def system_document_id(content: Any) -> str:
    """SYS-<26> document id for a system artefact (CR-DOC3-private_deployment-01)."""
    return PREFIXES["system"] + digest26(content)
