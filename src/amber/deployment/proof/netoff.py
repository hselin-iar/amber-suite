"""Network-off proof evaluation and report rendering (DOC3-private_deployment §P.3.12).

Pass rule (Parts A + B + C):
- A: network-off run completed the target set.
- B: capture shows `non_local_packets == 0` from compose/VM sources (host background is tracked
  separately and never fails the run on its own).
- C: `deployment.audit_run` is `ok`, chain intact, 0 `external` egress rows, and no
  `capture_discrepancy` findings.

`Darwin` (macOS Docker Desktop) is DEV MODE only and refuses writing a decision report.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from amber.core.contract.base import OpenModel, Status
from amber.core.contract.tasks.deployment import CaptureSummary
from amber.deployment.proof.capture import EdgeCounterSummary

__all__ = [
    "ProofMode",
    "ProofReport",
    "evaluate_proof",
    "render_proof_markdown",
    "write_proof_report",
]

ProofMode = Literal["dry_run", "live"]


class ProofReport(OpenModel):
    """Combined A + B + C evidence summary for a zero-egress proof or dry run."""

    mode: ProofMode
    host_os: str
    dev_mode_only: bool
    net_off_confirmed: bool
    capture: CaptureSummary
    edge_counter_before: int | None = None
    edge_counter_after: int | None = None
    pd_edge_drop_lines: int | None = None
    audit_status: Status
    external_egress_rows: int
    chain_intact: bool
    discrepancy_findings: list[str]
    passed: bool


def evaluate_proof(
    *,
    mode: ProofMode,
    host_os: str,
    net_off_confirmed: bool,
    capture: CaptureSummary,
    audit_status: Status,
    external_egress_rows: int,
    chain_intact: bool,
    discrepancy_findings: Sequence[str] = (),
    edge_counter: EdgeCounterSummary | None = None,
) -> ProofReport:
    """Evaluate the §P.3.12 proof pass rule over Parts A, B, and C."""
    discrepancies = list(discrepancy_findings)
    dev_mode_only = host_os == "Darwin"
    passed = (
        net_off_confirmed
        and capture.non_local_packets == 0
        and audit_status == "complete"
        and external_egress_rows == 0
        and chain_intact
        and not discrepancies
    )
    return ProofReport(
        mode=mode,
        host_os=host_os,
        dev_mode_only=dev_mode_only,
        net_off_confirmed=net_off_confirmed,
        capture=capture,
        edge_counter_before=None if edge_counter is None else edge_counter.before_drop,
        edge_counter_after=None if edge_counter is None else edge_counter.after_drop,
        pd_edge_drop_lines=None if edge_counter is None else edge_counter.pd_edge_drop_lines,
        audit_status=audit_status,
        external_egress_rows=external_egress_rows,
        chain_intact=chain_intact,
        discrepancy_findings=discrepancies,
        passed=passed,
    )


def render_proof_markdown(report: ProofReport) -> str:
    """Render one factual proof report without unverified claims."""
    lines = [
        f"# Zero-Egress Proof Report ({report.mode})",
        "",
        f"- Host OS: `{report.host_os}` (`dev_mode_only={report.dev_mode_only}`)",
        f"- Network-off run confirmed (A): `{report.net_off_confirmed}`",
        f"- Capture tool (B): `{report.capture.tool}` (`capture:{report.capture.capture_id}`)",
        f"- Capture file SHA-256: `{report.capture.file_sha256}`",
        f"- Compose CIDRs: `{', '.join(report.capture.compose_cidrs)}`",
        f"- Compose non-local packets: `{report.capture.non_local_packets}`",
        f"- Host background packets (informational): `{report.capture.host_background_packets}`",
        f"- Edge drop counter: `{report.capture.edge_drop_counter}`",
        (
            f"- Audit status (C): `{report.audit_status}` "
            f"(`external_rows={report.external_egress_rows}`, "
            f"`chain_intact={report.chain_intact}`)"
        ),
        f"- Discrepancies: `{len(report.discrepancy_findings)}`",
        f"- Verdict: `{'PASS' if report.passed else 'FAIL'}`",
    ]
    return "\n".join(lines) + "\n"


def write_proof_report(report: ProofReport, path: Path) -> None:
    """Write proof report files (`.json` and sibling `.md`), refusing macOS dev mode."""
    if report.dev_mode_only or report.host_os == "Darwin":
        raise ValueError("DEV MODE (macOS): no decision report is written on this host")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    md_path = path.with_suffix(".md")
    md_path.write_text(render_proof_markdown(report), encoding="utf-8")
