"""Network-off proof evaluation and report rendering (DOC3-private_deployment §P.3.12).

Pass rule (Parts A + B + C):
- A: network-off run completed the target set.
- B: capture shows `non_local_packets == 0` from compose/VM sources (host background is tracked
  separately and never fails the run on its own).
- C: `deployment.audit_run` is `complete`, chain intact, 0 `external` egress rows, no
  `capture_discrepancy` findings, and it cross-checked this capture (`capture:<capture_id>` with
  the capture file's sha256 in its `depends_on`, RT-10 passed).

A missing A or C never passes. A dry run is never a proof and is never written as a report.
`Darwin` (macOS Docker Desktop) is DEV MODE only and refuses writing a decision report.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from amber.core.contract.base import OpenModel, Status
from amber.core.contract.envelope import Envelope
from amber.core.contract.tasks.deployment import CaptureSummary
from amber.deployment import ids
from amber.deployment.proof.capture import EdgeCounterSummary

__all__ = [
    "AuditEvidence",
    "ProofMode",
    "ProofReport",
    "audit_evidence",
    "evaluate_proof",
    "render_proof_markdown",
    "write_proof_report",
]

ProofMode = Literal["dry_run", "live"]
AUDIT_SPECIALIST: Final = "private_deployment"
_INV1_ROWS = re.compile(r"^(\d+) external rows")


@dataclass(frozen=True)
class AuditEvidence:
    """Part C as read from one `deployment.audit_run` result envelope."""

    result_id: str
    status: Status
    external_egress_rows: int
    chain_intact: bool
    discrepancies: list[str]


def audit_evidence(envelope: Envelope, capture: CaptureSummary) -> AuditEvidence:
    """Read Part C from an `audit_run` envelope and cross-check it against this capture.

    Raises `ValueError` when the envelope is not a `private_deployment` result or an INV-1
    failure does not state its row count. A capture the audit did not read (no
    `capture:<capture_id>` dependency with this file's sha256, or no passing RT-10 row) is a
    discrepancy, so the proof fails."""
    if envelope.specialist.id != AUDIT_SPECIALIST:
        raise ValueError(f"not a deployment.audit_run result (specialist {envelope.specialist.id})")
    checks = envelope.checks_run
    chain_results = {c.result for c in checks if c.check_id == ids.PD_5}
    chain_broken_finding = any(
        f.type == "audit_log_gap" and f.payload.get("log_hash_chain_ok") is not True
        for f in envelope.findings
    )
    chain_intact = chain_results == {"pass"} and not chain_broken_finding

    external = 0
    for f in envelope.findings:
        if f.type == "egress_allowed":
            count = f.payload.get("calls_allowed_external")
            if not isinstance(count, int) or isinstance(count, bool) or count < 1:
                raise ValueError(f"egress_allowed {f.finding_id} has no calls_allowed_external")
            external += count
    for c in checks:
        if c.check_id == ids.INV_1 and c.result == "fail":
            m = _INV1_ROWS.match(c.message or "")
            if m is None:
                raise ValueError("INV-1 failure does not state its external row count")
            external += int(m.group(1))

    discrepancies = [f.finding_id for f in envelope.findings if f.type == "capture_discrepancy"]
    ref = f"capture:{capture.capture_id}"
    deps = [d for d in envelope.depends_on if d.ref_id == ref]
    if not deps:
        discrepancies.append(f"audit did not read {ref}")
    elif any(d.content_hash != capture.file_sha256 for d in deps):
        discrepancies.append(f"audit read {ref} with another file_sha256")
    rt10 = {c.result for c in checks if c.check_id == ids.RT_10}
    if rt10 != {"pass"}:
        discrepancies.append(f"audit RT-10 not passed ({', '.join(sorted(rt10)) or 'absent'})")
    return AuditEvidence(
        result_id=envelope.result_id,
        status=envelope.status,
        external_egress_rows=external,
        chain_intact=chain_intact,
        discrepancies=discrepancies,
    )


class ProofReport(OpenModel):
    """Combined A + B + C evidence summary for a zero-egress proof or dry run."""

    mode: ProofMode
    not_a_proof: bool
    """True for a dry run: recorded or partial inputs, never evidence."""
    host_os: str
    dev_mode_only: bool
    net_off_confirmed: bool
    capture: CaptureSummary
    edge_counter_before: int | None = None
    edge_counter_after: int | None = None
    pd_edge_drop_lines: int | None = None
    audit_result_id: str | None = None
    audit_status: Status | None
    """None when no audit_run result was supplied (Part C missing: never passes)."""
    external_egress_rows: int | None
    chain_intact: bool | None
    discrepancy_findings: list[str]
    passed: bool


def evaluate_proof(
    *,
    mode: ProofMode,
    host_os: str,
    net_off_confirmed: bool,
    capture: CaptureSummary,
    audit_status: Status | None,
    external_egress_rows: int | None,
    chain_intact: bool | None,
    discrepancy_findings: Sequence[str] = (),
    edge_counter: EdgeCounterSummary | None = None,
    audit_result_id: str | None = None,
) -> ProofReport:
    """Evaluate the §P.3.12 proof pass rule over Parts A, B, and C (a missing part fails)."""
    discrepancies = list(discrepancy_findings)
    dev_mode_only = host_os == "Darwin"
    passed = (
        net_off_confirmed
        and capture.non_local_packets == 0
        and audit_status == "complete"
        and external_egress_rows == 0
        and chain_intact is True
        and not discrepancies
    )
    return ProofReport(
        mode=mode,
        not_a_proof=mode == "dry_run",
        host_os=host_os,
        dev_mode_only=dev_mode_only,
        net_off_confirmed=net_off_confirmed,
        capture=capture,
        edge_counter_before=None if edge_counter is None else edge_counter.before_drop,
        edge_counter_after=None if edge_counter is None else edge_counter.after_drop,
        pd_edge_drop_lines=None if edge_counter is None else edge_counter.pd_edge_drop_lines,
        audit_result_id=audit_result_id,
        audit_status=audit_status,
        external_egress_rows=external_egress_rows,
        chain_intact=chain_intact,
        discrepancy_findings=discrepancies,
        passed=passed,
    )


def render_proof_markdown(report: ProofReport) -> str:
    """Render one factual proof report without unverified claims."""
    title = (
        "# Zero-Egress Proof DRY RUN: NOT A PROOF"
        if report.not_a_proof
        else "# Zero-Egress Proof Report (live)"
    )
    lines = [
        title,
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
            f"- Audit result (C): `{report.audit_result_id}` status `{report.audit_status}` "
            f"(`external_rows={report.external_egress_rows}`, "
            f"`chain_intact={report.chain_intact}`)"
        ),
        f"- Discrepancies: `{len(report.discrepancy_findings)}`",
        f"- Verdict: `{'PASS' if report.passed else 'FAIL'}`",
    ]
    return "\n".join(lines) + "\n"


def write_proof_report(report: ProofReport, path: Path) -> None:
    """Write proof report files (`.json` and sibling `.md`), refusing a dry run and macOS dev
    mode."""
    if report.not_a_proof or report.mode == "dry_run":
        raise ValueError("a dry run is not a proof: no decision report is written")
    if report.dev_mode_only or report.host_os == "Darwin":
        raise ValueError("DEV MODE (macOS): no decision report is written on this host")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    md_path = path.with_suffix(".md")
    md_path.write_text(render_proof_markdown(report), encoding="utf-8")
