"""The generator's case contract (DOC3-overall §3.11, DOC2 §2.9).

A family turns `(seed, params)` into a `Case`: documents + the Amber request + an answer key whose
rows use the contract's finding types plus `planted_issue_id`. A case is a pure function of
`(family, family_version, seed, params)`: `write_case` lays it out byte-identically on disk.

Answer keys come from the family's own planted values, never from model output (AP-08).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import Field

from amber.core.contract.base import SpecialistId, StrictModel, SubjectKey

__all__ = [
    "GENERATOR_VERSION",
    "AnswerKey",
    "Case",
    "CaseDocument",
    "Family",
    "FamilyParams",
    "GoldRow",
    "Provenance",
    "Split",
    "canonical_bytes",
    "provenance",
    "write_case",
]

GENERATOR_VERSION = "0.1.0"
Split = Literal["dev", "sealed", "adversarial", "ood"]


def canonical_bytes(obj: Any) -> bytes:
    """Sorted keys, no whitespace, UTF-8, trailing newline: the one on-disk JSON form."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return (text + "\n").encode()


class Provenance(StrictModel):
    """Carried by every artefact (DOC2 §2.9): synthetic, generator version, seed."""

    synthetic: Literal[True] = True
    generator_version: str = GENERATOR_VERSION
    family: str
    family_version: str
    seed: int
    params_hash: str


class CaseDocument(StrictModel):
    """One rendered file. `content` is the exact bytes written to `documents/<file_name>`."""

    document_id: str
    file_name: str = Field(pattern=r"^[A-Za-z0-9._-]+$")
    media_type: str
    content: bytes
    provenance: Provenance

    @property
    def sha256(self) -> str:
        return "sha256:" + hashlib.sha256(self.content).hexdigest()


class GoldRow(StrictModel):
    """One expected finding. `planted_issue_id` names the issue the family planted (None: clean)."""

    subject_key: SubjectKey
    finding_type: str
    severity: Literal["info", "review", "blocking"] | None = None
    fields: dict[str, Any] = Field(default_factory=dict[str, Any])
    planted_issue_id: str | None = None
    dangerous_if_missed: bool = False


class AnswerKey(StrictModel):
    answerable: bool = True
    rows: list[GoldRow]
    provenance: Provenance


class Case(StrictModel):
    case_id: str = Field(pattern=r"^[A-Za-z0-9._-]+$")
    specialist: SpecialistId
    tool: str
    family: str
    split: Split
    documents: list[CaseDocument]
    request: dict[str, Any]
    """The Amber request body (`Request` fields); validated by the specialist at run time."""
    key: AnswerKey
    provenance: Provenance


class FamilyParams(StrictModel):
    """Base for a family's parameters. Families subclass it; values are part of the case hash."""

    split: Split = "dev"


class Family(Protocol):
    """`families/<specialist>/<family>.py` exposes one of these as `FAMILY`."""

    name: str
    version: str
    specialist: SpecialistId
    params_model: type[FamilyParams]

    def generate(self, seed: int, params: FamilyParams) -> Case: ...


def provenance(family: Family, seed: int, params: FamilyParams) -> Provenance:
    digest = hashlib.sha256(canonical_bytes(params.model_dump(mode="json"))).hexdigest()
    return Provenance(
        family=family.name, family_version=family.version, seed=seed, params_hash="sha256:" + digest
    )


def write_case(case: Case, root: Path) -> Path:
    """Write `root/<split>/<case_id>/{case,request,key}.json` and `documents/*`; return the dir.

    `case.json` holds metadata and the document manifest (sha256 per file), never the bytes.
    """
    out = root / case.split / case.case_id
    docs = out / "documents"
    docs.mkdir(parents=True, exist_ok=True)
    for doc in case.documents:
        (docs / doc.file_name).write_bytes(doc.content)
    meta: Mapping[str, Any] = {
        "case_id": case.case_id,
        "specialist": case.specialist,
        "tool": case.tool,
        "family": case.family,
        "split": case.split,
        "provenance": case.provenance.model_dump(mode="json"),
        "documents": [
            {
                "document_id": d.document_id,
                "file_name": d.file_name,
                "media_type": d.media_type,
                "sha256": d.sha256,
                "provenance": d.provenance.model_dump(mode="json"),
            }
            for d in case.documents
        ],
    }
    (out / "case.json").write_bytes(canonical_bytes(meta))
    (out / "request.json").write_bytes(canonical_bytes(case.request))
    (out / "key.json").write_bytes(canonical_bytes(case.key.model_dump(mode="json")))
    return out
