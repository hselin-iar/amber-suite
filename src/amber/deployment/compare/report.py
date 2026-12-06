"""ParityReport -> JSON + Markdown; the disclosure text builder and its lint
(DOC3-private_deployment §P.3.8 "Report", §P.2.7).

`disclosure()` fills a code template with numbers and metric names only, and every report passes
`lint_disclosure()`, which rejects the claim words DOC3 lists. The report states a measured gap
on this case set, these models and this hardware; it never states that the runs match.

`ReportSide.models` are `ModelEntryView`s, but an eval manifest records `EvalModelEntryView`s
(no context size, no licence): those two fields are written as `0` / `"not_recorded"` rather
than guessed. `ReportSide.hardware` is a `HardwareProfile`, which an eval manifest does not carry
(`EvalHardwareProfile`): it stays None and the Markdown metadata block shows the manifest's GPU,
VRAM, CPU and RAM.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Final

from amber.core.contract import ids as core_ids
from amber.core.contract.tasks.deployment import (
    ComparisonKind,
    EvalRunManifest,
    ModelEntryView,
    OutputFormat,
    ParityReport,
    ParityRow,
    ReportSide,
)
from amber.core.domain.stats import wilson_interval
from amber.deployment.compare.sources import EvalRun

__all__ = [
    "FORBIDDEN_DISCLOSURE",
    "NOT_RECORDED",
    "build_report",
    "disclosure",
    "lint_disclosure",
    "report_sha256",
    "to_markdown",
    "write_report",
]

FORBIDDEN_DISCLOSURE: Final = (
    "equi" + "valent",
    "parity achieved",
    "same quality",
    "sec" + "ure",
    "com" + "pliant",
    "ap" + "proved",
    "cert" + "ified",
    "air-" + "gapped",
    "guar" + "anteed",
    "as good as",
)
NOT_RECORDED: Final = "not_recorded"


def lint_disclosure(text: str) -> list[str]:
    """The forbidden phrases found in `text` (case-insensitive, whole words)."""
    low = text.lower()
    return [w for w in FORBIDDEN_DISCLOSURE if re.search(rf"\b{re.escape(w)}\b", low)]


def disclosure(rows: Sequence[ParityRow], pd20_specialists: Sequence[str], *, n_cases: int) -> str:
    specialists = sorted({r.specialist for r in rows})
    review = sum(r.flag == "review" for r in rows)
    blocking = sum(r.flag == "blocking" for r in rows)
    pd20 = (
        f"PD-20 fired for {', '.join(pd20_specialists)}."
        if pd20_specialists
        else "PD-20 did not fire."
    )
    text = (
        f"Measured gap between two runs over {n_cases} cases"
        f" ({len(specialists)} specialists: {', '.join(specialists) or 'none'}), {len(rows)} cells;"
        f" {review} flagged for review, {blocking} blocking. {pd20}"
        " 95% intervals come from a paired case bootstrap and are wide at this sample size."
        " The numbers hold for this case set, these models and this hardware only."
    )
    hits = lint_disclosure(text)
    if hits:
        raise ValueError(f"disclosure text contains forbidden words: {hits}")
    return text


def _views(manifest: EvalRunManifest) -> list[ModelEntryView]:
    return [
        ModelEntryView.model_validate(
            {
                "alias": m.alias,
                "location": m.location,
                "provider": m.provider,
                "model_id": m.model_id,
                "weights_sha256": m.weights_sha256,
                "quant": m.quant,
                "ctx_tokens_configured": 0,
                "licence": NOT_RECORDED,
            }
        )
        for m in manifest.models
    ]


def _versions(run: EvalRun, attr: str) -> dict[str, str]:
    seen: dict[str, set[str]] = {}
    for c in run.cases:
        seen.setdefault(c.specialist, set()).add(getattr(c, attr))
    return {s: ",".join(sorted(v)) for s, v in sorted(seen.items())}


def _side(run: EvalRun) -> ReportSide:
    return ReportSide(
        eval_run_id=run.manifest.eval_run_id,
        run_id=None,
        profile_hash=run.manifest.profile_hash,
        models=_views(run.manifest),
        hardware=None,
        prompt_versions=_versions(run, "prompt_version"),
        rule_pack_versions=_versions(run, "rule_pack_version"),
    )


def report_sha256(report: ParityReport) -> str:
    """sha256 of the canonical JSON of the report without `report_sha256`."""
    body = report.model_dump(mode="json", exclude={"report_sha256"})
    return "sha256:" + hashlib.sha256(core_ids.canonical_json(body).encode()).hexdigest()


def build_report(
    *,
    comparison_kind: ComparisonKind,
    case_set_hash: str,
    base: EvalRun,
    cand: EvalRun,
    rows: Sequence[ParityRow],
    pd20_specialists: Sequence[str],
    created_at: datetime,
    disclosure_text: str | None = None,
) -> ParityReport:
    """`disclosure_text` defaults to `disclosure(...)`; any text is linted (ValueError)."""
    n_cases = base.manifest.n_cases
    text = disclosure_text or disclosure(rows, pd20_specialists, n_cases=n_cases)
    hits = lint_disclosure(text)
    if hits:
        raise ValueError(f"disclosure text contains forbidden words: {hits}")
    report_id = "PAR-" + core_ids.digest26(
        [
            case_set_hash,
            base.manifest.eval_run_id,
            cand.manifest.eval_run_id,
            created_at.date().isoformat(),
        ]
    )
    draft = ParityReport(
        report_id=report_id,
        comparison_kind=comparison_kind,
        case_set_hash=case_set_hash,
        baseline=_side(base),
        candidate=_side(cand),
        rows=list(rows),
        pd20_fired=bool(pd20_specialists),
        pd20_specialists=list(pd20_specialists),  # type: ignore[arg-type]
        disclosure_text=text,
        created_at=created_at,
        report_sha256="sha256:" + "0" * 64,
    )
    return draft.model_copy(update={"report_sha256": report_sha256(draft)})


# --- Markdown -----------------------------------------------------------------------------------


def _fmt(value: object) -> str:
    return "-" if value is None else str(value)


def _ci(row: ParityRow) -> str:
    return "-" if row.delta_ci95 is None else f"[{row.delta_ci95[0]}, {row.delta_ci95[1]}]"


def _label(row: ParityRow) -> str:
    parts = [row.metric]
    if row.field_type != "_all":
        parts.append(f"({row.field_type})")
    if row.scope is not None:
        parts.append(f"{row.scope} {'cold' if row.cold else 'warm'}")
    return " ".join(parts)


def _hardware(manifest: EvalRunManifest) -> str:
    hw = manifest.hardware
    if hw is None:
        return "not recorded"
    return (
        f"gpu={_fmt(hw.gpu)} vram_mb={_fmt(hw.vram_mb)} cpu={_fmt(hw.cpu)} ram_mb={_fmt(hw.ram_mb)}"
    )


def to_markdown(report: ParityReport, base: EvalRun, cand: EvalRun) -> str:
    lines = [f"# Measured gap report {report.report_id}", "", report.disclosure_text, ""]
    for specialist in sorted({r.specialist for r in report.rows}):
        rows = [r for r in report.rows if r.specialist == specialist]
        lines += [
            f"## {specialist}",
            "",
            "| metric | baseline | candidate | delta | 95% interval | n | tolerance | flag |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for r in rows:
            if r.metric == "agreement_2x2":
                continue
            lines.append(
                f"| {_label(r)} | {_fmt(r.baseline_value)} | {_fmt(r.candidate_value)} | "
                f"{_fmt(r.delta)} | {_ci(r)} | {r.n_items} | {_fmt(r.tolerance)} | {r.flag} |"
            )
        for r in rows:
            if r.metric == "dangerous_error_rate" and r.counts:
                n = r.counts.get("items", 0)
                for side in ("baseline", "candidate"):
                    k = r.counts.get(side, 0)
                    lo, hi = wilson_interval(k, n)
                    lines.append(
                        f"\nDangerous errors, {side}: {k} of {n} items "
                        f"(Wilson 95% [{lo:.4f}, {hi:.4f}])."
                    )
            if r.metric == "agreement_2x2" and r.counts:
                c = r.counts
                lines += [
                    "",
                    "| | candidate right | candidate wrong |",
                    "|---|---|---|",
                    f"| baseline right | {c['both_right']} | {c['baseline_only']} |",
                    f"| baseline wrong | {c['candidate_only']} | {c['both_wrong']} |",
                ]
        lines.append("")
    lines += ["## Metadata", ""]
    for name, side, run in (
        ("baseline", report.baseline, base),
        ("candidate", report.candidate, cand),
    ):
        models = "; ".join(
            f"{m.alias} {m.location} {m.provider} {m.model_id} weights={_fmt(m.weights_sha256)} "
            f"quant={_fmt(m.quant)}"
            for m in side.models
        )
        lines += [
            f"- {name}: eval_run_id={side.eval_run_id} profile_hash={side.profile_hash}",
            f"  - models: {models or 'none recorded'}",
            f"  - hardware: {_hardware(run.manifest)}",
            f"  - model pinned on: {_fmt(run.manifest.baseline_provider_model_pinned_on)}",
            f"  - prompt versions: {json.dumps(side.prompt_versions, sort_keys=True)}",
            f"  - rule-pack versions: {json.dumps(side.rule_pack_versions, sort_keys=True)}",
            f"  - protocol hash: {_fmt(run.manifest.protocol_hash)}",
        ]
    lines += [
        f"- case_set_hash: {report.case_set_hash}",
        f"- report_sha256: {report.report_sha256}",
        f"- created_at: {report.created_at.isoformat()}",
        "",
    ]
    return "\n".join(lines)


def write_report(
    report: ParityReport, base: EvalRun, cand: EvalRun, out_dir: Path, output_format: OutputFormat
) -> list[Path]:
    """`parity_<report_id>.json` and/or `.md` under `out_dir`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    if output_format in ("json", "both"):
        path = out_dir / f"parity_{report.report_id}.json"
        path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
        written.append(path)
    if output_format in ("md", "both"):
        path = out_dir / f"parity_{report.report_id}.md"
        path.write_text(to_markdown(report, base, cand), encoding="utf-8")
        written.append(path)
    return written
