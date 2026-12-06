"""Eval harness (DOC3-overall §3.11): cases x specialist x mode x runs (default 3).

Runners are registered per specialist (`register_runner`); a runner turns (case, run config,
repeat) into the specialist's envelope plus latency. `score_run` is pure: the same case and the
same run output always give the same `EvalCaseResult`. The harness writes the receiver-owned
file seam `reports/eval/<eval_run_id>/{manifest.json,cases.jsonl}` (DOC3-private §P.2.7) and a
harness sidecar `run.json` (split, ablation, family per case) that the scorecard reads.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import pkgutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from amber.core.contract.envelope import Envelope
from amber.core.contract.registries import ErrorCode
from amber.core.llm.quota import watch_quota
from amber.eval import reextract, scorers
from amber.eval.ablations import RunConfig
from amber.eval.results import (
    EvalCaseResult,
    EvalItemResult,
    EvalRunManifest,
    LatencySample,
    ModelEntryView,
)
from amber.eval.splits import case_hash
from amber.generator.case import Case, Split

__all__ = [
    "EvalRun",
    "QuotaPaused",
    "RunOutput",
    "Runner",
    "eval_run_id_for",
    "get_runner",
    "load_scorers",
    "register_runner",
    "run_eval",
    "score_run",
]


@dataclass(frozen=True)
class RunOutput:
    envelope: Envelope
    latency: LatencySample


class Runner(Protocol):
    async def __call__(self, case: Case, config: RunConfig, repeat: int) -> RunOutput: ...


_RUNNERS: dict[str, Runner] = {}


def register_runner(specialist: str, runner: Runner) -> None:
    _RUNNERS[specialist] = runner


def get_runner(specialist: str) -> Runner:
    try:
        return _RUNNERS[specialist]
    except KeyError:
        raise LookupError(f"no eval runner registered for {specialist}") from None


def load_scorers() -> None:
    """Import every `amber.eval.scorers.<folder>` module so its registration line runs."""
    for mod in pkgutil.iter_modules(scorers.__path__):
        if not mod.name.startswith("_"):
            importlib.import_module(f"{scorers.__name__}.{mod.name}")


def _sha(value: str) -> str:
    return value if value.startswith("sha256:") else "sha256:" + value


def _claims(case: Case, envelope: Envelope) -> dict[str, tuple[int, int, int]]:
    """finding_id -> (claims_total, first_pass_verified, unsupported), by re-extraction."""
    docs = {d.document_id: (d.content, d.media_type) for d in case.documents}
    evidence = {e.evidence_id: e for e in envelope.evidence}
    checks = {c.evidence_id: c for c in reextract.check_citations(list(evidence.values()), docs)}
    out: dict[str, tuple[int, int, int]] = {}
    for f in envelope.findings:
        cited = [checks[e] for e in f.evidence_ids if e in checks]
        verified = sum(1 for e in f.evidence_ids if e in evidence and evidence[e].verified)
        missing = sum(1 for e in f.evidence_ids if e not in evidence)
        out[f.finding_id] = (
            len(cited) + missing,
            verified,
            sum(1 for c in cited if not c.supported) + missing,
        )
    return out


def score_run(case: Case, output: RunOutput, *, eval_run_id: str, repeat: int) -> EvalCaseResult:
    env = output.envelope
    items = scorers.get_scorer(case.specialist)(case, env)
    claims = _claims(case, env)
    by_digest: dict[tuple[str, str | None], tuple[int, int, int]] = {}
    for f in env.findings:
        by_digest.setdefault((f.subject_key, f.type), claims[f.finding_id])
    scored: list[EvalItemResult] = []
    for item in items:
        total, verified, unsupported = by_digest.get(
            (item.subject_key, item.finding_type), (0, 0, 0)
        )
        scored.append(
            item.model_copy(
                update={
                    "claims_total": item.claims_total or total,
                    "claims_first_pass_verified": item.claims_first_pass_verified or verified,
                    "unsupported_claims": item.unsupported_claims or unsupported,
                }
            )
        )
    return EvalCaseResult(
        eval_run_id=eval_run_id,
        case_id=case.case_id,
        specialist=case.specialist,
        repeat=repeat,
        case_answerable=case.key.answerable,
        status=env.status,
        abstained=env.status in ("abstained", "needs_human"),
        run_id=env.run.run_id,
        correlation_id=env.correlation_id,
        profile_hash=_sha(env.run.profile_hash),
        prompt_version=env.run.prompt_version,
        rule_pack_version=env.run.rule_pack_version,
        mode=env.run.mode,
        items=scored,
        latency=output.latency,
    )


@dataclass(frozen=True)
class EvalRun:
    out_dir: Path
    manifest: EvalRunManifest
    results: list[EvalCaseResult]
    split: Split
    ablation: str


def eval_run_id_for(case_set_hash: str, split: Split, config: RunConfig, repeats: int) -> str:
    raw = json.dumps(
        [
            case_set_hash,
            split,
            config.ablation,
            config.mode,
            config.profile,
            repeats,
            sorted((k, str(v)) for k, v in config.flags.items()),
        ],
        separators=(",", ":"),
    )
    return f"EVAL-{split}-{config.ablation}-{hashlib.sha256(raw.encode()).hexdigest()[:12]}"


def _dump(model: Any) -> str:
    return json.dumps(model.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))


class QuotaPaused(RuntimeError):
    """Raised when a dev run hits a provider quota or a retryable model interruption.

    Raised before the repeat is scored or checkpointed, so the pause is never recorded as a
    result. `retry_after_s` is the provider's own hint when it gave one.
    """

    def __init__(self, message: str, *, retry_after_s: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


_QUOTA_TOKENS = ("http 429", "quota", "rate limit", "rate_limit", "resource exhausted")


def _quota_interruption(envelope: Envelope) -> str | None:
    """Return a diagnostic message if `envelope.errors` records a quota or transient model stall."""
    for err in envelope.errors:
        msg_low = err.message.lower()
        is_transient_model = err.code == ErrorCode.MODEL_UNAVAILABLE and (
            err.retryable or any(tok in msg_low for tok in ("429", "quota", "rate"))
        )
        if is_transient_model or any(tok in msg_low for tok in _QUOTA_TOKENS):
            return f"{err.code}: {err.message}"
    return None


def _write_checkpoint(path: Path, content: str) -> None:
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        temporary = Path(stream.name)
        stream.write(content)
    temporary.replace(path)


async def run_eval(
    cases: Sequence[Case],
    *,
    split: Split,
    case_set_hash: str,
    config: RunConfig,
    repeats: int = 3,
    reports: Path = Path("reports"),
    models: Sequence[ModelEntryView] = (),
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    checkpoint: Path | None = None,
    expected_profile_hash: str | None = None,
    execution_hash: str | None = None,
) -> EvalRun:
    """Evaluate one locked selection. An optional dev checkpoint has one sequential writer.

    The runner must raise on an interrupted repeat before returning a scoreable output.
    """
    if not cases:
        raise ValueError(f"split {split} has no cases for this selection")
    eval_run_id = eval_run_id_for(case_set_hash, split, config, repeats)
    ordered = sorted(cases, key=lambda c: c.case_id)
    if checkpoint is not None:
        if (
            split != "dev"
            or any(c.split != "dev" for c in ordered)
            or not expected_profile_hash
            or not execution_hash
            or len({c.case_id for c in ordered}) != len(ordered)
        ):
            raise ValueError("Checkpointing requires dev cases and pinned profile/execution hashes")
        expected_profile = _sha(expected_profile_hash)
        identity = json.dumps(
            {
                "eval_run_id": eval_run_id,
                "profile_hash": expected_profile,
                "execution_hash": execution_hash,
                "cases": {c.case_id: case_hash(c) for c in ordered},
                "models": [entry.model_dump(mode="json") for entry in models],
                "repeats": repeats,
            },
            sort_keys=True,
        )
        checkpoint.mkdir(parents=True, exist_ok=True)
        metadata = checkpoint / "identity.json"
        if metadata.exists():
            if metadata.read_text(encoding="utf-8") != identity:
                raise ValueError("Dev checkpoint identity changed")
        else:
            if any(checkpoint.iterdir()):
                raise ValueError("Dev checkpoint has rows without its identity")
            _write_checkpoint(metadata, identity)
    else:
        expected_profile = None
    results: list[EvalCaseResult] = []
    for case in ordered:
        runner = get_runner(case.specialist)
        for repeat in range(1, repeats + 1):
            path = checkpoint / f"{len(results):06d}.json" if checkpoint is not None else None
            if path is not None and path.exists():
                row = EvalCaseResult.model_validate_json(path.read_bytes())
                if (
                    row.eval_run_id != eval_run_id
                    or row.case_id != case.case_id
                    or row.repeat != repeat
                    or row.specialist != case.specialist
                    or row.mode != config.mode
                    or row.profile_hash != expected_profile
                ):
                    raise ValueError(f"Invalid dev checkpoint row: {case.case_id} repeat {repeat}")
            else:
                with watch_quota() as quota_hits:
                    output = await runner(case, config, repeat)
                if quota_hits:
                    # The adapter saw a provider 429 even if the specialist swallowed it into an
                    # ordinary envelope: an exact signal, with or without a checkpoint.
                    waits = [h.retry_after_s for h in quota_hits if h.retry_after_s is not None]
                    raise QuotaPaused(
                        f"{case.case_id} repeat {repeat} paused on provider quota "
                        f"({len(quota_hits)} refused call(s))",
                        retry_after_s=max(waits) if waits else None,
                    )
                if checkpoint is not None:
                    interrupted = _quota_interruption(output.envelope)
                    if interrupted is not None:
                        raise QuotaPaused(
                            f"{case.case_id} repeat {repeat} paused on quota ({interrupted})"
                        )
                row = score_run(case, output, eval_run_id=eval_run_id, repeat=repeat)
                if path is not None:
                    if row.profile_hash != expected_profile:
                        raise ValueError("Dev runner reported a different deployment profile")
                    _write_checkpoint(path, _dump(row))
            results.append(row)
    profile_hashes = sorted({r.profile_hash for r in results})
    if len(profile_hashes) != 1:
        raise ValueError(f"one eval run must use one deployment profile, got {profile_hashes}")
    manifest = EvalRunManifest(
        eval_run_id=eval_run_id,
        case_set_hash=case_set_hash,
        protocol_hash=None,
        profile_hash=profile_hashes[0],
        models=list(models),
        hardware=None,
        n_cases=len(cases),
        repeats=repeats,
        specialists=sorted({c.specialist for c in cases}),
        created_at=now(),
    )
    out = reports / "eval" / eval_run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "manifest.json").write_text(_dump(manifest) + "\n")
    (out / "cases.jsonl").write_text("".join(_dump(r) + "\n" for r in results))
    sidecar = {
        "eval_run_id": eval_run_id,
        "split": split,
        "ablation": config.ablation,
        "mode": config.mode,
        "profile": config.profile,
        "flags": {k: str(v) for k, v in sorted(config.flags.items())},
        "families": {c.case_id: c.family for c in cases},
    }
    (out / "run.json").write_text(json.dumps(sidecar, sort_keys=True, indent=2) + "\n")
    return EvalRun(out, manifest, results, split, config.ablation)
