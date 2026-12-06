"""Load and check the two eval runs `compare_runs` compares (DOC3-private_deployment §P.2.7,
§P.3.8 "Run-pair fingerprint", §P.6 T-4, E13).

The harness writes `reports/eval/<eval_run_id>/manifest.json` (one `EvalRunManifest`) and
`cases.jsonl` (one `EvalCaseResult` per case x specialist x repeat). Nothing here computes
correctness or opens an answer key: it reads what the scorers wrote.

Every inconsistency fails closed with a `CompareRefused` (the envelope is `blocked`): a missing or
unreadable file, a manifest that names another run, a superseded manifest (`STALE_INPUT`),
unequal `case_set_hash`es, different specialist sets, a case present in one run only, a case
whose `profile_hash` is not its manifest's, a repeat count that differs from the manifest or
between the runs or is below `parity.min_repeats`, a gold item of one run with no item for the
same `subject_key` in the other run's same case, specialist and repeat, and (cloud_vs_private) a
candidate with no GPU recorded (E13). A gap in the inputs never reads as a measured gap of zero.

Gold items: §P.3.8 has the harness write every gold key into `EvalCaseResult.items`, as the
emitted finding or as an omission entry (`finding_type` None), and `EvalItemResult.correct` is
None only for a key with no gold row. So each run must carry an item for every gold key of the
other run (an item with `correct` not None, or an omission entry); a run that lost items (an
`error` result with `items: []`) would otherwise count fewer dangerous errors and hide PD-20. An
extra finding (`correct` None) in one run only is an extra, not a gap.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.deployment import (
    ComparisonKind,
    EvalCaseResult,
    EvalItemResult,
    EvalRunManifest,
)

__all__ = [
    "BASELINE_FIELD",
    "CANDIDATE_FIELD",
    "CASES_FILE",
    "MANIFEST_FILE",
    "CompareRefused",
    "EvalRun",
    "check_pair",
    "load_eval_run",
]

MANIFEST_FILE: Final = "manifest.json"
CASES_FILE: Final = "cases.jsonl"
BASELINE_FIELD: Final = "/task/baseline_eval_run_id"
CANDIDATE_FIELD: Final = "/task/candidate_eval_run_id"
CASE_SET_FIELD: Final = "/task/case_set_hash"
SPECIALISTS_FIELD: Final = "/task/specialists"
_RUN_ID: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class CompareRefused(Exception):
    """The comparison is refused: `blocked` with `code` at `field` (§P.6 T-4)."""

    def __init__(self, code: ErrorCode, field: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.field = field
        self.message = message


@dataclass(frozen=True)
class EvalRun:
    manifest: EvalRunManifest
    cases: tuple[EvalCaseResult, ...]
    manifest_sha256: str
    cases_sha256: str


def _sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def load_eval_run(root: Path, eval_run_id: str, *, field: str) -> EvalRun:
    """Read one eval run. `eval_run_id` is a caller reference, never a path: anything but a plain
    id is refused before the filesystem is touched."""
    if not _RUN_ID.fullmatch(eval_run_id) or ".." in eval_run_id:
        raise CompareRefused(ErrorCode.SCHEMA_INVALID, field, "eval_run_id is not a plain id")
    directory = root / eval_run_id
    try:
        manifest_raw = (directory / MANIFEST_FILE).read_bytes()
        cases_raw = (directory / CASES_FILE).read_bytes()
    except OSError:
        raise CompareRefused(
            ErrorCode.SCHEMA_INVALID, field, f"eval run {eval_run_id} has no readable files"
        ) from None
    try:
        manifest = EvalRunManifest.model_validate_json(manifest_raw)
        cases = tuple(
            EvalCaseResult.model_validate_json(line)
            for line in cases_raw.decode("utf-8").splitlines()
            if line.strip()
        )
    except (ValidationError, UnicodeDecodeError) as exc:
        raise CompareRefused(
            ErrorCode.SCHEMA_INVALID,
            field,
            f"eval run {eval_run_id} files do not validate ({type(exc).__name__})",
        ) from None
    if manifest.eval_run_id != eval_run_id or any(c.eval_run_id != eval_run_id for c in cases):
        raise CompareRefused(
            ErrorCode.SCHEMA_INVALID, field, f"eval run {eval_run_id} files name another run"
        )
    if not cases:
        raise CompareRefused(
            ErrorCode.SCHEMA_INVALID, field, f"eval run {eval_run_id} has no cases"
        )
    return EvalRun(manifest, cases, _sha(manifest_raw), _sha(cases_raw))


def _repeats(run: EvalRun, field: str) -> dict[tuple[str, str], list[int]]:
    """(case_id, specialist) -> repeat numbers; each group must hold exactly 1..R once."""
    groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    answerable: dict[tuple[str, str], set[bool]] = defaultdict(set)
    for c in run.cases:
        if c.profile_hash != run.manifest.profile_hash:
            raise CompareRefused(
                ErrorCode.SCHEMA_INVALID,
                field,
                f"case {c.case_id} of {run.manifest.eval_run_id} ran under another profile",
            )
        groups[(c.case_id, c.specialist)].append(c.repeat)
        answerable[(c.case_id, c.specialist)].add(c.case_answerable)
    expected = list(range(1, run.manifest.repeats + 1))
    for key, reps in groups.items():
        if sorted(reps) != expected:
            raise CompareRefused(
                ErrorCode.SCHEMA_INVALID,
                field,
                f"case {key[0]} ({key[1]}) of {run.manifest.eval_run_id} has repeats "
                f"{sorted(reps)}, manifest says {run.manifest.repeats}",
            )
        if len(answerable[key]) != 1:
            raise CompareRefused(
                ErrorCode.SCHEMA_INVALID, field, f"case {key[0]} changes case_answerable"
            )
    if len({case_id for case_id, _ in groups}) != run.manifest.n_cases:
        raise CompareRefused(
            ErrorCode.SCHEMA_INVALID,
            field,
            f"{run.manifest.eval_run_id} holds a different number of cases than its manifest",
        )
    if {s for _, s in groups} != set(run.manifest.specialists):
        raise CompareRefused(
            ErrorCode.SCHEMA_INVALID,
            field,
            f"{run.manifest.eval_run_id} cases and manifest name different specialists",
        )
    return groups


def check_complete(run: EvalRun, field: str) -> None:
    """Refuse an eval run whose cases fall short of its own manifest (cases or repeats)."""
    _repeats(run, field)


def _is_gold(item: EvalItemResult) -> bool:
    return item.correct is not None or item.finding_type is None


def _check_gold_items(base: EvalRun, cand: EvalRun) -> None:
    """Refuse when a gold item of either run has no item with its subject_key in the other run
    for the same (case_id, specialist, repeat)."""
    keys: dict[str, dict[tuple[str, str, int], set[str]]] = {}
    for name, run in (("baseline", base), ("candidate", cand)):
        keys[name] = {
            (c.case_id, c.specialist, c.repeat): {i.subject_key for i in c.items} for c in run.cases
        }
    for name, run, other, field in (
        ("baseline", base, "candidate", CANDIDATE_FIELD),
        ("candidate", cand, "baseline", BASELINE_FIELD),
    ):
        for c in run.cases:
            present = keys[other].get((c.case_id, c.specialist, c.repeat), set())
            lost = sorted(
                i.subject_key for i in c.items if _is_gold(i) and i.subject_key not in present
            )
            if lost:
                raise CompareRefused(
                    ErrorCode.SCHEMA_INVALID,
                    field,
                    f"case {c.case_id} ({c.specialist}) repeat {c.repeat}: the {other} run has no "
                    f"item for {len(lost)} gold key(s) of the {name} run ({lost[0]}); a missing "
                    "item is not scored",
                )


def check_pair(
    base: EvalRun,
    cand: EvalRun,
    *,
    case_set_hash: str,
    comparison_kind: ComparisonKind,
    specialists: Sequence[str] | None,
    min_repeats: int,
) -> list[str]:
    """Refuse an unequal pair (T-4, E13); return the specialists to compare, sorted."""
    for run, field in ((base, BASELINE_FIELD), (cand, CANDIDATE_FIELD)):
        if run.manifest.superseded_by is not None:
            raise CompareRefused(
                ErrorCode.STALE_INPUT,
                field,
                f"eval run {run.manifest.eval_run_id} is superseded by "
                f"{run.manifest.superseded_by}",
            )
        if run.manifest.case_set_hash != case_set_hash:
            raise CompareRefused(
                ErrorCode.SCHEMA_INVALID,
                CASE_SET_FIELD,
                f"eval run {run.manifest.eval_run_id} ran another case set",
            )
        if run.manifest.repeats < min_repeats:
            raise CompareRefused(
                ErrorCode.SCHEMA_INVALID,
                field,
                f"eval run {run.manifest.eval_run_id} has {run.manifest.repeats} repeats; "
                f"parity.min_repeats is {min_repeats}",
            )
    if set(base.manifest.specialists) != set(cand.manifest.specialists):
        raise CompareRefused(
            ErrorCode.SCHEMA_INVALID, SPECIALISTS_FIELD, "the two runs cover different specialists"
        )
    if base.manifest.repeats != cand.manifest.repeats:
        raise CompareRefused(
            ErrorCode.SCHEMA_INVALID, CANDIDATE_FIELD, "the two runs have different repeat counts"
        )
    base_groups = _repeats(base, BASELINE_FIELD)
    cand_groups = _repeats(cand, CANDIDATE_FIELD)
    if set(base_groups) != set(cand_groups):
        missing = sorted({k[0] for k in set(base_groups) ^ set(cand_groups)})
        raise CompareRefused(
            ErrorCode.SCHEMA_INVALID,
            CANDIDATE_FIELD,
            f"cases present in one run only: {', '.join(missing[:5])}",
        )
    _check_gold_items(base, cand)
    if comparison_kind == "cloud_vs_private":
        hw = cand.manifest.hardware
        if hw is None or not hw.gpu:
            raise CompareRefused(
                ErrorCode.SCHEMA_INVALID,
                CANDIDATE_FIELD,
                "the candidate run records no GPU (E13): a CPU-only or unrecorded run is not "
                "compared",
            )
    present: list[str] = sorted({str(s) for s in base.manifest.specialists})
    if specialists is None:
        return present
    unknown = sorted(set(specialists) - set(present))
    if unknown:
        raise CompareRefused(
            ErrorCode.SCHEMA_INVALID,
            SPECIALISTS_FIELD,
            f"specialists not in both runs: {', '.join(unknown)}",
        )
    return sorted(set(specialists))
