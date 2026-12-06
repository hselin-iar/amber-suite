"""Smoke-test report builder and Markdown/JSON writer (DOC3 §P.3.13)."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from amber.core.contract.base import OpenModel
from amber.core.contract.tasks.deployment import HardwareProfile, Sha256
from amber.deployment.smoke.decide import CandidateStats, SmokeDecision, VariantStats

__all__ = [
    "SmokeReport",
    "build_report",
    "render_markdown",
    "write_report",
]

FORBIDDEN_REPORT_WORDS = (
    "ap" + "proved",
    "equivalent",
    "qualified",
    "licensed",
    "guar" + "anteed",
    "cert" + "ified",
    "com" + "pliant",
    "sec" + "ure",
    "air-" + "gapped",
)


class SmokeReport(OpenModel):
    report_id: str
    created_at: datetime
    protocol_hash: Sha256
    server_digest: str
    hardware: HardwareProfile
    rows: list[VariantStats]
    decision: SmokeDecision
    tool_call_parse_rates: dict[str, float]
    prompt_versions: dict[str, str]
    report_sha256: Sha256


def _check_no_forbidden_words(text: str) -> None:
    low = text.lower()
    for word in FORBIDDEN_REPORT_WORDS:
        if re.search(rf"\b{re.escape(word)}\b", low):
            raise ValueError(f"smoke report text contains forbidden word {word!r} (DOC3 R2)")


def _flatten_rows(candidates: list[CandidateStats]) -> list[VariantStats]:
    rows: list[VariantStats] = []
    for cand in candidates:
        for key in sorted(cand.variants):
            rows.append(cand.variants[key])
    return rows


def build_report(
    decision: SmokeDecision,
    *,
    hardware: HardwareProfile,
    protocol_hash: Sha256,
    server_digest: str,
    created_at: datetime,
    prompt_versions: dict[str, str],
    tool_call_parse_rates: dict[str, float] | None = None,
    report_id: str | None = None,
) -> SmokeReport:
    rows = _flatten_rows(decision.candidates)
    rid = report_id or f"smoke_{created_at.strftime('%Y%m%dT%H%M%SZ')}"
    draft_payload = {
        "report_id": rid,
        "created_at": created_at.isoformat(),
        "protocol_hash": protocol_hash,
        "server_digest": server_digest,
        "hardware": hardware.model_dump(mode="json"),
        "rows": [r.model_dump(mode="json") for r in rows],
        "decision": decision.model_dump(mode="json"),
        "tool_call_parse_rates": dict(tool_call_parse_rates or {}),
        "prompt_versions": dict(prompt_versions),
    }
    digest = (
        "sha256:"
        + hashlib.sha256(
            json.dumps(
                draft_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8")
        ).hexdigest()
    )
    report = SmokeReport(
        report_id=rid,
        created_at=created_at,
        protocol_hash=protocol_hash,
        server_digest=server_digest,
        hardware=hardware,
        rows=rows,
        decision=decision,
        tool_call_parse_rates=dict(tool_call_parse_rates or {}),
        prompt_versions=dict(prompt_versions),
        report_sha256=digest,
    )
    _check_no_forbidden_words(render_markdown(report))
    return report


def render_markdown(report: SmokeReport) -> str:
    hw = report.hardware
    lines: list[str] = [
        f"# Smoke Test Report ({report.report_id})",
        "",
        f"- Protocol hash: `{report.protocol_hash}`",
        f"- Server digest: `{report.server_digest}`",
        f"- Report hash: `{report.report_sha256}`",
        (
            f"- Hardware (`{hw.hw_id}`): OS={hw.os} {hw.os_build or ''}, "
            f"GPU={hw.gpu_name or 'none'} ({hw.vram_total_mb or 0} MB VRAM), "
            f"driver={hw.driver_version or 'n/a'}, CPU={hw.cpu}, RAM={hw.ram_gb} GB, "
            f"runtime={hw.runtime}"
        ),
        (
            "- Prompt versions: "
            + ", ".join(f"`{k}={v}`" for k, v in sorted(report.prompt_versions.items()))
        ),
        "",
        (
            "| Candidate | Variant | Field Acc | Verifier Pass | JSON 1st/Repair | "
            "Wrong Valid Schema | Abs (Ans/Unans) | Dangerous | p50/p95 ms (S1 / S2) | "
            "tok/s | VRAM Peak MB | Max Ctx | Tool Parse | Eligible |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report.rows:
        v_rate = f"{r.verifier_pass_claims}/{r.claims_total} ({r.verifier_pass_rate:.1%})"
        acc = f"{r.field_accuracy_points} pts ({r.field_accuracy_rate:.1%})"
        js = f"{r.json_valid_first}/{r.json_valid_after_repair}/{r.runs_count}"
        wvs = f"{r.wrong_valid_schema_count} ({r.wrong_valid_schema_rate:.1%})"
        abst = (
            f"{r.abstained_answerable}/{r.answerable_runs} ; "
            f"{r.abstained_unanswerable}/{r.unanswerable_runs}"
        )
        s2_str = f"{r.step2_p50_ms}/{r.step2_p95_ms}" if r.step2_p50_ms is not None else "n/a"
        lat = (
            f"{r.latency_p50_ms}/{r.latency_p95_ms} ({r.step1_p50_ms}/{r.step1_p95_ms} ; {s2_str})"
        )
        tool_rate = f"{r.tool_call_parse_rate:.1%}" if r.tool_call_parse_rate is not None else "n/a"
        elig = "pass" if r.eligible else "fail (" + "; ".join(r.failed_criteria) + ")"
        lines.append(
            f"| {r.candidate_id} | {r.variant} | {acc} | {v_rate} | {js} | {wvs} | {abst} | "
            f"{r.dangerous_errors} | {lat} | {r.tokens_per_s_mean:.1f} | {r.vram_peak_mb} | "
            f"{r.max_stable_ctx} | {tool_rate} | {elig} |"
        )
    d = report.decision
    lines.extend(
        [
            "",
            f"## Decision: `{d.outcome}`",
            "",
            f"- Reason: {d.reason}",
            f"- Selected candidate: `{d.selected_candidate_id or 'none'}`",
            f"- Selected variant: `{d.selected_variant or 'none'}`",
            f"- Used stretch: `{d.used_stretch}`",
            f"- Fallback: `{d.fallback or 'none'}`",
            "",
            "## SmokeTestResult links",
            "",
        ]
    )
    for cand in d.candidates:
        ids: list[str] = []
        for k in sorted(cand.variants):
            ids.extend(cand.variants[k].result_ids)
        lines.append(
            f"- `{cand.candidate_id}` ({len(ids)} rows): "
            + ", ".join(ids[:6])
            + (" ..." if len(ids) > 6 else "")
        )
    lines.append("")
    return "\n".join(lines)


def write_report(report: SmokeReport, directory: Path) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"smoke_{report.created_at.strftime('%Y-%m-%d')}"
    md_path = directory / f"{stem}.md"
    json_path = directory / f"{stem}.json"
    md_text = render_markdown(report)
    _check_no_forbidden_words(md_text)
    json_path.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(md_text, encoding="utf-8")
    return json_path, md_path
