"""Located repair messages (DOC3-overall §3.4).

"V3 failed: quote says 15 s, claim says 10 s at DOC-… p.14 bbox(…)". The agent loop feeds these
back for at most 2 repairs per claim (budget in AgentLoop), then abstains.
"""

from __future__ import annotations

from amber.core.contract.evidence import Evidence

__all__ = ["located", "repair_message"]


def located(evidence: Evidence) -> str:
    """Where the evidence points, in words a model can act on."""
    if evidence.document_id is None or evidence.locator is None:
        log = evidence.verifier_log or {}
        expr = log.get("expr_id")
        return f"computed {expr}" if expr else f"evidence {evidence.evidence_id}"
    loc = evidence.locator
    parts = [f"{evidence.document_id} p.{loc.page}"]
    if loc.table_id is not None:
        parts.append(f"table {loc.table_id} row {loc.row} col {loc.col}")
    if loc.char_span is not None:
        parts.append(f"chars {loc.char_span[0]}-{loc.char_span[1]}")
    if loc.bbox is not None:
        parts.append("bbox(" + ", ".join(f"{v:.1f}" for v in loc.bbox) + ")")
    return " ".join(parts)


def repair_message(check: str, reason: str, evidence: Evidence) -> str:
    return f"{check} failed: {reason} at {located(evidence)}"
