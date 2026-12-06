"""Parity family `deployment.parity` (DOC3-private_deployment §P.10): two synthetic eval runs over
one case set, with a planted gap, as input to `deployment.compare_runs`.

Scenarios `DP-PI-PAR-01..10`: 01 identical runs (deltas 0), 02 candidate accuracy down on one
field type (`parity_gap(accuracy_below_tolerance)` review), 03 candidate abstains more
(`abstention_above_tolerance` review), 04 dangerous errors 3 vs 2 (PD-20 blocking), 05 equal
counts (not fired), 06 a finding on one side only (omission/extra), 07 a verdict differs on the
same subject (disagree), 08 unequal `case_set_hash` (blocked), 09 cold vs warm latencies,
10 CPU-only candidate (refused). Documents are the harness file seam (`manifest.json`,
`cases.jsonl` per run); the key holds the expected `parity_*` cells (fields compared against the
finding payload's `row`, `gap_kind`, `pd20_fired`) and the request's `expected` the status.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import Field

from amber.core.contract.base import SpecialistId
from amber.core.contract.ids import subject_key
from amber.core.contract.tasks.deployment import (
    SPECIALIST_ID,
    SUBJECT_FAMILY,
    EvalCaseResult,
    EvalFieldScore,
    EvalHardwareProfile,
    EvalItemResult,
    EvalModelEntryView,
    EvalRunManifest,
    LatencySample,
)
from amber.generator.case import (
    AnswerKey,
    Case,
    CaseDocument,
    FamilyParams,
    GoldRow,
    provenance,
)
from amber.generator.families import register_family
from amber.generator.seed import rng

__all__ = ["FAMILY", "SCENARIOS", "ParityFamily", "ParityParams"]

Scenario = Literal[
    "PAR-01",
    "PAR-02",
    "PAR-03",
    "PAR-04",
    "PAR-05",
    "PAR-06",
    "PAR-07",
    "PAR-08",
    "PAR-09",
    "PAR-10",
]
SCENARIOS: tuple[str, ...] = tuple(f"PAR-{i:02d}" for i in range(1, 11))
FIELD_TYPES = ("quantity", "requirement_id")
DEFAULT_SPECIALISTS: tuple[SpecialistId, ...] = ("spec_submittal_compliance", "bid_leveling")
REPEATS = 3
CREATED = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
_Q = Decimal("0.000001")


class ParityParams(FamilyParams):
    scenario: Scenario | None = None
    """Defaults to `SCENARIOS[seed % 10]`."""
    specialists: list[SpecialistId] = Field(
        default_factory=lambda: list(DEFAULT_SPECIALISTS), min_length=1, max_length=4
    )
    n_cases: int = Field(default=20, ge=4, le=120)
    """Cases per specialist (DOC3: 20 to 120; 4 allowed for fast unit fixtures)."""


def _sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def _digest(word: str) -> str:
    return _sha(f"outcome:{word}")


def _sk(specialist: str, case_id: str) -> str:
    return subject_key("spec_cell", {"specialist": specialist, "case_id": case_id})


def _item(
    specialist: str,
    case_id: str,
    *,
    wrong_field: str | None = None,
    correct: bool | None = True,
    dangerous: bool = False,
    verdict: str = "ok",
    finding: bool = True,
    key: str | None = None,
) -> EvalItemResult:
    scores = [
        EvalFieldScore(
            field_type=ft,
            score="omitted" if not finding else ("wrong" if ft == wrong_field else "exact"),
        )
        for ft in FIELD_TYPES
    ]
    return EvalItemResult(
        subject_key=key or _sk(specialist, case_id),
        finding_type="spec_finding" if finding else None,
        severity="review" if finding else None,
        outcome_digest=_digest(verdict) if finding else None,
        correct=correct,
        dangerous_error=dangerous,
        field_scores=scores,
        claims_total=2 if finding else 0,
        claims_first_pass_verified=2 if finding else 0,
        json_valid_first_try=True if finding else None,
        json_valid_after_repair=True if finding else None,
        wrong_valid_schema=False if finding else None,
    )


def _run(
    eval_run_id: str,
    profile_hash: str,
    specialists: list[SpecialistId],
    n_cases: int,
    scenario: str,
    candidate: bool,
    base_ms: int,
) -> list[EvalCaseResult]:
    out: list[EvalCaseResult] = []
    for s_idx, spec in enumerate(specialists):
        first = s_idx == 0
        n_wrong = n_cases // 7 + 1
        n_abst = n_cases // 4 + 1
        for c in range(1, n_cases + 1):
            case_id = f"SYN-PAR-{spec[:4].upper()}-{c:03d}"
            for rep in range(1, REPEATS + 1):
                items: list[EvalItemResult]
                abstained = False
                kw: dict[str, Any] = {}
                if candidate and first and scenario == "PAR-02" and c <= n_wrong:
                    kw = {"wrong_field": "quantity", "correct": False, "verdict": "wrong"}
                if scenario in ("PAR-04", "PAR-05") and first:
                    limit = 3 if candidate and scenario == "PAR-04" else 2
                    if c <= limit:
                        kw = {"correct": False, "dangerous": True, "verdict": "wrong"}
                if candidate and first and scenario == "PAR-07" and c == 1:
                    kw = {"correct": False, "verdict": "wrong"}
                items = [_item(spec, case_id, **kw)]
                if candidate and first and scenario == "PAR-06":
                    if c == 1:
                        items = [_item(spec, case_id, finding=False, correct=False)]
                    elif c == 2:
                        items.append(
                            _item(spec, case_id, correct=None, key=_sk(spec, case_id + "-X"))
                        )
                if candidate and first and scenario == "PAR-03" and c <= n_abst:
                    abstained = True
                    items = [_item(spec, case_id, finding=False, correct=False)]
                cold = scenario == "PAR-09" and c == 1 and rep == 1
                ms = base_ms * (4 if cold else 1) + 10 * c
                out.append(
                    EvalCaseResult(
                        eval_run_id=eval_run_id,
                        case_id=case_id,
                        specialist=spec,
                        repeat=rep,
                        case_answerable=True,
                        status="abstained" if abstained else "complete",
                        abstained=abstained,
                        run_id=f"RUN-{eval_run_id}-{case_id}-{rep}",
                        correlation_id=f"COR-{eval_run_id}-{case_id}-{rep}",
                        profile_hash=profile_hash,
                        prompt_version=f"{spec}@v1",
                        rule_pack_version=f"{spec}-0.1.0",
                        mode="pipeline",
                        items=items,
                        latency=LatencySample(
                            per_llm_call_ms=[ms // 2, ms // 2],
                            specialist_run_ms=ms,
                            end_to_end_ms=ms + 50,
                            cold=cold,
                        ),
                        tokens_per_s=Decimal("40.0") if candidate else None,
                        vram_peak_mb=6144 if candidate else None,
                        ctx_tokens=16384 if candidate else None,
                    )
                )
    return out


def _manifest(
    eval_run_id: str,
    case_set_hash: str,
    profile_hash: str,
    specialists: list[SpecialistId],
    n_cases: int,
    *,
    local: bool,
    gpu: str | None,
) -> EvalRunManifest:
    model = (
        EvalModelEntryView(
            alias="mid",
            location="LOCAL",
            provider="llamacpp",
            model_id="syn-local-mid",
            weights_sha256=_sha("syn-local-mid-weights"),
            quant="Q4_K_M",
        )
        if local
        else EvalModelEntryView(
            alias="mid", location="CLOUD", provider="syn-byok", model_id="syn-cloud-mid"
        )
    )
    return EvalRunManifest(
        eval_run_id=eval_run_id,
        case_set_hash=case_set_hash,
        protocol_hash=None,
        profile_hash=profile_hash,
        models=[model],
        hardware=EvalHardwareProfile(gpu=gpu, vram_mb=24576 if gpu else None, cpu="SYN-CPU")
        if local
        else None,
        n_cases=n_cases,
        repeats=REPEATS,
        specialists=specialists,
        created_at=CREATED,
    )


def _cell_key(case_set_hash: str, specialist: str, metric: str, **extra: Any) -> str:
    ids: dict[str, Any] = {
        "case_set_hash": case_set_hash,
        "specialist": specialist,
        "field_type": extra.pop("field_type", "_all"),
        "metric": metric,
    }
    ids.update(extra)
    return subject_key(SUBJECT_FAMILY["parity_metric"], ids)


def _gold(scenario: str, csh: str, spec: str, n_cases: int) -> tuple[list[GoldRow], dict[str, Any]]:
    pid = f"DP-PI-{scenario}"
    rows: list[GoldRow] = []
    expected: dict[str, Any] = {"status": "complete"}

    def row(type_: str, severity: str, metric: str, fields: dict[str, Any], **extra: Any) -> None:
        rows.append(
            GoldRow(
                subject_key=_cell_key(csh, spec, metric, **dict(extra)),
                finding_type=type_,
                severity=severity,  # type: ignore[arg-type]
                fields={"metric": metric, **fields},
                planted_issue_id=pid,
                dangerous_if_missed=type_ == "parity_gap" and severity == "blocking",
            )
        )

    if scenario == "PAR-01":
        row("parity_metric", "info", "per_field_accuracy", {"delta": "0.000000", "flag": "none"})
    elif scenario == "PAR-02":
        row(
            "parity_gap",
            "review",
            "per_field_accuracy",
            {"gap_kind": "accuracy_below_tolerance", "flag": "review"},
            field_type="quantity",
        )
    elif scenario == "PAR-03":
        row(
            "parity_gap",
            "review",
            "abstention_rate_answerable",
            {"gap_kind": "abstention_above_tolerance", "flag": "review"},
        )
    elif scenario == "PAR-04":
        row(
            "parity_gap",
            "blocking",
            "dangerous_error_rate",
            {"gap_kind": "dangerous_error_excess", "pd20_fired": True, "flag": "blocking"},
        )
        expected = {"status": "blocked", "pd20_specialists": [spec]}
    elif scenario == "PAR-05":
        row("parity_metric", "info", "dangerous_error_rate", {"flag": "none"})
    elif scenario == "PAR-06":
        row("parity_metric", "info", "agreement_2x2", {"flag": "none"})
    elif scenario == "PAR-07":
        agree = (Decimal(n_cases - 1) / Decimal(n_cases)).quantize(_Q)
        row("parity_metric", "info", "per_item_agreement", {"candidate_value": str(agree)})
    elif scenario == "PAR-08":
        expected = {"status": "blocked", "error_code": "SCHEMA_INVALID"}
    elif scenario == "PAR-09":
        row(
            "parity_metric",
            "info",
            "latency_p50_ms",
            {"flag": "none"},
            scope="per_specialist_run",
            cold=True,
        )
    else:
        expected = {"status": "blocked", "error_code": "SCHEMA_INVALID"}
    return rows, expected


def _jsonl(cases: list[EvalCaseResult]) -> bytes:
    return "".join(c.model_dump_json() + "\n" for c in cases).encode()


class ParityFamily:
    name: str = "deployment.parity"
    version: str = "1"
    specialist: SpecialistId = SPECIALIST_ID
    params_model: type[FamilyParams] = ParityParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = ParityParams.model_validate(params.model_dump())
        scenario = p.scenario or SCENARIOS[seed % len(SCENARIOS)]
        r = rng(seed, f"{self.name}:{scenario}")
        tag = f"{r.randrange(16**6):06X}"
        prov = provenance(self, seed, p)
        csh = _sha(f"{self.name}:{scenario}:{seed}:{p.n_cases}:{','.join(p.specialists)}")
        base_id, cand_id = f"EVAL-SYN-CLOUD-{tag}", f"EVAL-SYN-PRIVATE-{tag}"
        base_ph, cand_ph = _sha(f"profile:cloud:{tag}"), _sha(f"profile:private:{tag}")
        total = p.n_cases * len(p.specialists)
        base_m = _manifest(base_id, csh, base_ph, p.specialists, total, local=False, gpu=None)
        cand_csh = _sha(f"other:{csh}") if scenario == "PAR-08" else csh
        gpu = None if scenario == "PAR-10" else "SYN-GPU-24GB"
        cand_m = _manifest(cand_id, cand_csh, cand_ph, p.specialists, total, local=True, gpu=gpu)
        base_cases = _run(base_id, base_ph, p.specialists, p.n_cases, scenario, False, 900)
        cand_cases = _run(cand_id, cand_ph, p.specialists, p.n_cases, scenario, True, 1400)
        docs = [
            CaseDocument(
                document_id=f"DOC-{run_id}-{name.split('.')[0]}",
                file_name=f"{run_id}.{name}",
                media_type=media,
                content=content,
                provenance=prov,
            )
            for run_id, manifest, cases in (
                (base_id, base_m, base_cases),
                (cand_id, cand_m, cand_cases),
            )
            for name, media, content in (
                ("manifest.json", "application/json", manifest.model_dump_json().encode()),
                ("cases.jsonl", "application/x-ndjson", _jsonl(cases)),
            )
        ]
        rows, expected = _gold(scenario, csh, p.specialists[0], p.n_cases)
        return Case(
            case_id=f"DP-{scenario}-{p.split}-{seed:04d}",
            specialist=SPECIALIST_ID,
            tool="deployment.compare_runs",
            family=self.name,
            split=p.split,
            documents=docs,
            request={
                "task": {
                    "comparison_kind": "cloud_vs_private",
                    "baseline_eval_run_id": base_id,
                    "candidate_eval_run_id": cand_id,
                    "case_set_hash": csh,
                    "bootstrap_resamples": 200,
                },
                "scenario": scenario,
                "expected": expected,
            },
            key=AnswerKey(rows=rows, provenance=prov),
            provenance=prov,
        )


FAMILY = ParityFamily()
register_family(FAMILY)
