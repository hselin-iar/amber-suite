"""The harness's file seam to `deployment.compare_runs` (DOC3-private_deployment §P.2.7, DP-S-3).

`eval/harness.py` writes `reports/eval/<eval_run_id>/manifest.json` (one `EvalRunManifest`) and
`cases.jsonl` (one `EvalCaseResult` per case x specialist x repeat). The receiver owns these
models; until A12 creates `core/contract/tasks/deployment.py` they live here, the same way
`ModelEntry` waits in `core/llm/models.py`.

# TODO(A12): move these models into `core/contract/tasks/deployment.py` and re-export them here.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field

from amber.core.contract.base import SpecialistId, Status, StrictModel, SubjectKey

__all__ = [
    "EvalCaseResult",
    "EvalFieldScore",
    "EvalItemResult",
    "EvalRunManifest",
    "HardwareProfile",
    "LatencySample",
    "Mode",
    "ModelEntryView",
    "Sha256",
]

Sha256 = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
Mode = Literal["agentic", "pipeline"]
FieldScore = Literal["exact", "tolerance_ok", "wrong", "omitted", "hallucinated"]


class EvalFieldScore(StrictModel):
    field_type: str
    score: FieldScore
    """Omission is not hallucination (ExtractBench rule, DOC2 §S.10.3)."""


class EvalItemResult(StrictModel):
    """One emitted finding, or one gold key with no finding (`finding_type` None)."""

    subject_key: SubjectKey
    finding_type: str | None
    severity: Literal["info", "review", "blocking"] | None
    outcome_digest: str | None
    correct: bool | None
    """None: no gold row for this key (an extra finding)."""
    dangerous_error: bool = False
    field_scores: list[EvalFieldScore] = Field(default_factory=list[EvalFieldScore])
    claims_total: int = 0
    claims_first_pass_verified: int = 0
    unsupported_claims: int = 0
    json_valid_first_try: bool | None = None
    json_valid_after_repair: bool | None = None
    wrong_valid_schema: bool | None = None


class LatencySample(StrictModel):
    per_llm_call_ms: list[int]
    specialist_run_ms: int
    end_to_end_ms: int | None = None
    cold: bool = False
    tool_calls: int | None = None
    repairs: int | None = None
    tokens_used: int | None = None
    cost_usd: Decimal | None = None


class EvalCaseResult(StrictModel):
    eval_run_id: str
    case_id: str
    specialist: SpecialistId
    repeat: int = Field(ge=1, le=5)
    case_answerable: bool
    status: Status
    abstained: bool
    """abstained := status in {abstained, needs_human}."""
    run_id: str
    correlation_id: str
    profile_hash: Sha256
    prompt_version: str
    rule_pack_version: str
    mode: Mode
    items: list[EvalItemResult]
    latency: LatencySample
    tokens_per_s: Decimal | None = None
    vram_peak_mb: int | None = None
    ctx_tokens: int | None = None


class ModelEntryView(StrictModel):
    """The public part of a `core/llm` ModelEntry (no base_url, no key env)."""

    alias: str
    location: str
    provider: str
    model_id: str
    family: str | None = None
    weights_sha256: Sha256 | None = None
    quant: str | None = None


class HardwareProfile(StrictModel):
    gpu: str | None = None
    vram_mb: int | None = None
    cpu: str | None = None
    ram_mb: int | None = None


class EvalRunManifest(StrictModel):
    eval_run_id: str
    case_set_hash: Sha256
    protocol_hash: Sha256 | None
    profile_hash: Sha256
    models: list[ModelEntryView]
    hardware: HardwareProfile | None
    n_cases: int
    repeats: int
    specialists: list[SpecialistId]
    created_at: datetime
    superseded_by: str | None = None
    baseline_provider_model_pinned_on: date | None = None
