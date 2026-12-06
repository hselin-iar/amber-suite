"""Smoke-test protocol, candidate shortlist, frozen cases and result models (DOC3 §P.3.13)."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast

import yaml
from pydantic import Field, model_validator

from amber.core.contract.base import OpenModel, StrictModel
from amber.core.contract.tasks.deployment import PLACEHOLDER_BASIS, FieldScore, Sha256

REPO_ROOT = Path(__file__).resolve().parents[4]
CANDIDATES_PATH = REPO_ROOT / "config" / "deployment" / "smoke_candidates.yaml"
PROTOCOL_PATH = REPO_ROOT / "eval" / "smoke" / "protocol.yaml"
PROTOCOL_LOCK = REPO_ROOT / "eval" / "smoke" / "protocol.lock"
SMOKE_SCHEMA_PATH = REPO_ROOT / "schemas" / "local" / "smoke_extraction.json"

SmokeDomain = Literal["compliance", "bid_leveling", "lead_time"]
SmokeVariant = Literal["one_step", "two_step"]


class ProtocolLockError(ValueError):
    """The smoke protocol is unlocked, mismatched, or still holds unsigned placeholders."""


class SmokePage(StrictModel):
    page: int = Field(ge=1)
    text: str = Field(min_length=1)


class SmokeExpectedField(StrictModel):
    found: bool
    value_text: str | None = None
    unit: str | None = None
    page: int | None = Field(default=None, ge=1)
    quote: str | None = None
    numeric_value: str | None = None


class SmokeFieldSpec(StrictModel):
    field: str = Field(min_length=1)
    description: str = Field(min_length=1)
    comparator: Literal["eq", "max", "min", "contains"] = "eq"
    tolerance: Decimal = Decimal(0)
    expected: SmokeExpectedField


class SmokeCase(StrictModel):
    case_id: str = Field(pattern=r"^SMK-[0-9]{2}$")
    domain: SmokeDomain
    answerable: bool
    doc_id: str = Field(min_length=1)
    doc_type: str = Field(min_length=1)
    pages: list[SmokePage] = Field(min_length=1)
    fields: list[SmokeFieldSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_expected_quotes_on_pages(self) -> SmokeCase:
        page_text = {p.page: p.text for p in self.pages}
        for spec in self.fields:
            exp = spec.expected
            if exp.found:
                if exp.page is None or exp.quote is None or exp.page not in page_text:
                    raise ValueError(f"{self.case_id}.{spec.field}: missing page or quote")
                if exp.quote not in page_text[exp.page]:
                    raise ValueError(
                        f"{self.case_id}.{spec.field}: expected quote missing on page {exp.page}"
                    )
        return self


class SmokeExtractedItem(StrictModel):
    field: str
    value_text: str
    unit: str | None
    page: int = Field(ge=0)
    quote: str
    found: bool


class SmokeExtractionOutput(StrictModel):
    items: list[SmokeExtractedItem]


class SmokeTestResult(OpenModel):
    """One smoke-test row per (candidate, variant, repeat, case) matching `smoke_test_result`."""

    result_id: str
    protocol_hash: Sha256
    candidate_id: str
    variant: SmokeVariant
    repeat: int = Field(ge=1, le=5)
    hw_id: str
    case_id: str
    case_answerable: bool
    field_scores: dict[str, FieldScore]
    json_valid_first: bool
    json_valid_after_repair: bool | None = None
    verifier_pass_claims: int = Field(ge=0)
    claims_total: int = Field(ge=0)
    abstained: bool
    dangerous_error: bool
    latency_ms_step1: int = Field(ge=0)
    latency_ms_step2: int | None = Field(default=None, ge=0)
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    tokens_per_s: float = Field(ge=0.0)
    vram_peak_mb: int | None = Field(default=None, ge=0)
    ctx_tokens: int = Field(gt=0)
    chat_format: str | None = None


class SmokeCandidateEntry(StrictModel):
    id: str = Field(min_length=1)
    family: str | None = None
    repo: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")
    file: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    quant: str | None = None
    size_gb: float | None = None
    vram_tiers: list[int] = Field(default_factory=list[int])
    revision: str = Field(min_length=1)
    licence: str = Field(min_length=1)
    sha256: str | None = None
    is_stretch: bool = False
    notes: str | None = None
    basis: str = Field(min_length=1)

    @property
    def is_placeholder(self) -> bool:
        rev = self.revision.strip().lower()
        return (
            self.basis.startswith(PLACEHOLDER_BASIS)
            or rev in ("", "tbd")
            or rev.startswith("<")
            or len(rev) != 40
        )


class SmokeCandidatesFile(StrictModel):
    version: int = Field(ge=1)
    basis: str = Field(min_length=1)
    candidates: list[SmokeCandidateEntry] = Field(min_length=1)

    def by_id(self, candidate_id: str) -> SmokeCandidateEntry:
        for entry in self.candidates:
            if entry.id == candidate_id:
                return entry
        raise KeyError(f"unknown smoke candidate {candidate_id!r}")


class LadderConfig(StrictModel):
    start_ctx: int = Field(ge=1024)
    steps: list[int] = Field(min_length=1)
    vram_reserve_mb: int = Field(ge=0)
    prompt_fill_ratio: float = Field(gt=0.0, le=1.0)


class DecisionRuleConfig(StrictModel):
    max_dangerous_errors: int = Field(ge=0)
    min_json_valid_after_repair: int = Field(ge=0)
    min_max_stable_ctx: int = Field(ge=1024)
    max_latency_p95_ms: int = Field(gt=0)
    verifier_pass_tie_numerator: int = Field(ge=0)
    verifier_pass_tie_denominator: int = Field(gt=0)
    allowed_licences: list[str] = Field(min_length=1)
    fallback_status: Literal["t1_extraction_only"] = "t1_extraction_only"
    basis: str = Field(min_length=1)


class ProtocolCaseRef(StrictModel):
    case_id: str = Field(pattern=r"^SMK-[0-9]{2}$")
    domain: SmokeDomain
    path: str = Field(min_length=1)
    sha256: Sha256


class SmokeProtocol(StrictModel):
    version: int = Field(ge=1)
    basis: str = Field(min_length=1)
    server_image_digest: str = Field(min_length=1)
    server_flags: list[str] = Field(min_length=1)
    ladder: LadderConfig
    variants: list[SmokeVariant] = Field(min_length=1)
    repeats: int = Field(ge=1, le=5)
    tool_selection_prompts: int = Field(ge=1)
    cases: list[ProtocolCaseRef] = Field(min_length=1)
    decision_rule: DecisionRuleConfig


def _canonical_sha256(data: Any) -> Sha256:
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load_candidates(path: Path = CANDIDATES_PATH) -> SmokeCandidatesFile:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return SmokeCandidatesFile.model_validate(raw)


def load_protocol(path: Path = PROTOCOL_PATH) -> tuple[SmokeProtocol, Sha256]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    proto = SmokeProtocol.model_validate(raw)
    return proto, _canonical_sha256(proto.model_dump(mode="json"))


def current_hash(path: Path = PROTOCOL_PATH) -> Sha256:
    _, digest = load_protocol(path)
    return digest


def committed_hash(lock: Path = PROTOCOL_LOCK) -> str | None:
    if not lock.exists():
        return None
    text = lock.read_text(encoding="utf-8").strip()
    return text or None


def freeze(
    path: Path = PROTOCOL_PATH,
    lock: Path = PROTOCOL_LOCK,
    *,
    candidates_path: Path | None = CANDIDATES_PATH,
) -> Sha256:
    """Write `protocol.lock`. Refuses placeholders or overwriting a different frozen hash."""
    proto, digest = load_protocol(path)
    if proto.basis.startswith(PLACEHOLDER_BASIS) or proto.server_image_digest.startswith(
        PLACEHOLDER_BASIS
    ):
        raise ProtocolLockError(
            "cannot freeze smoke protocol while server_image_digest or basis is a placeholder"
        )
    if candidates_path is not None:
        cands = load_candidates(candidates_path)
        if cands.basis.startswith(PLACEHOLDER_BASIS) or any(
            c.is_placeholder for c in cands.candidates
        ):
            raise ProtocolLockError(
                "cannot freeze smoke protocol while candidates still carry placeholder revisions"
            )
    old = committed_hash(lock)
    if old is not None and old != digest:
        raise ProtocolLockError(
            f"protocol.lock already frozen at {old}; bump version and update lock in a reviewed PR"
        )
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(digest + "\n", encoding="utf-8")
    return digest


def verify_protocol_lock(path: Path = PROTOCOL_PATH, lock: Path = PROTOCOL_LOCK) -> Sha256:
    """Return the committed hash when `protocol.lock` matches `protocol.yaml`, else raise."""
    expected = committed_hash(lock)
    if expected is None:
        raise ProtocolLockError(
            f"{lock} is missing; freeze smoke protocol hash before candidate runs"
        )
    actual = current_hash(path)
    if expected != actual:
        raise ProtocolLockError(
            f"smoke protocol hash mismatch: lock has {expected}, file computes {actual}"
        )
    return actual


def load_smoke_cases(
    protocol_path: Path = PROTOCOL_PATH, protocol: SmokeProtocol | None = None
) -> list[SmokeCase]:
    proto = protocol if protocol is not None else load_protocol(protocol_path)[0]
    base_dir = protocol_path.parent
    cases: list[SmokeCase] = []
    for ref in proto.cases:
        case_path = (base_dir / ref.path).resolve()
        raw_bytes = case_path.read_bytes()
        digest = "sha256:" + hashlib.sha256(raw_bytes).hexdigest()
        if digest != ref.sha256:
            raise ProtocolLockError(
                f"frozen case {ref.case_id} hash mismatch: expected {ref.sha256}, got {digest}"
            )
        case = SmokeCase.model_validate(json.loads(raw_bytes.decode("utf-8")))
        if case.case_id != ref.case_id or case.domain != ref.domain:
            raise ProtocolLockError(f"case file {case_path} metadata differs from protocol ref")
        cases.append(case)
    return cases


def load_smoke_schema(path: Path = SMOKE_SCHEMA_PATH) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))
