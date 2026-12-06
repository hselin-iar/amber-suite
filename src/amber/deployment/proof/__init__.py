"""Zero-egress capture parsers and network-off proof helpers (DOC3-private_deployment §P.3.12)."""

from __future__ import annotations

from amber.deployment.proof.capture import (
    DEFAULT_TCPDUMP_FILTER,
    LOCAL_DST_NETWORKS,
    EdgeCounterSummary,
    edge_counter_delta,
    parse_tcpdump_lines,
    sha256_file,
    summarise_pktmon_text,
    summarise_tcpdump,
    summarise_wf_log,
)
from amber.deployment.proof.netoff import (
    AuditEvidence,
    ProofMode,
    ProofReport,
    audit_evidence,
    evaluate_proof,
    render_proof_markdown,
    write_proof_report,
)

__all__ = [
    "DEFAULT_TCPDUMP_FILTER",
    "LOCAL_DST_NETWORKS",
    "AuditEvidence",
    "EdgeCounterSummary",
    "ProofMode",
    "ProofReport",
    "audit_evidence",
    "edge_counter_delta",
    "evaluate_proof",
    "parse_tcpdump_lines",
    "render_proof_markdown",
    "sha256_file",
    "summarise_pktmon_text",
    "summarise_tcpdump",
    "summarise_wf_log",
    "write_proof_report",
]
