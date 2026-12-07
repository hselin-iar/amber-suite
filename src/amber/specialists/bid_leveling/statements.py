"""Price-free Finding.statement templates and gated priced variants (DOC3 §P.2.3, §P.3.2)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = ["statement_for", "statement_priced_for", "term_statement", "topic"]

_TOPICS = {
    "X-FRT": "freight",
    "X-OFL": "offloading and lifting",
    "X-STO": "storage",
    "X-SU": "start-up",
    "X-FAT": "factory acceptance testing",
    "X-FLD": "field assembly and testing",
    "X-FUEL": "fuel, oil and consumables",
    "X-CX": "commissioning support",
    "X-TRN": "training",
    "X-SPR": "spare parts",
    "X-ACC": "accessories and controls",
    "X-WAR": "warranty",
    "X-TAX": "taxes and duties",
    "C-ESC": "price escalation",
    "C-PAY": "payment terms",
    "C-LD": "liquidated damages",
    "C-LIA": "limits on liability",
    "C-FM": "force majeure and supply disruption",
    "C-TTL": "title and risk of loss",
    "C-TERMS": "the seller's own terms and conditions",
    "Q-SUB": "a proposed substitute product",
    "Q-DEV": "a deviation from the specification",
    "Q-ADD": "addenda acknowledgement",
    "Q-ALW": "an allowance",
}
_STANCE = {
    "excluded": "excluded",
    "included": "included",
    "conditional": "subject to a condition",
    "by_others": "left to others",
    "at_additional_cost": "charged extra",
}
_QUOTE_MAX = 140


def topic(code: object) -> str:
    return _TOPICS.get(str(code), "a term that is not classified")


def term_statement(bidder: str, code: str | None, polarity: str, clause: str | None) -> str:
    """One quote clause in plain words. `clause` is quoted only when the caller found no money
    in it, so the statement stays price-free."""
    stated = _STANCE.get(polarity, polarity.replace("_", " "))
    head = f"Bidder {bidder}: {topic(code)}, {stated}."
    words = " ".join((clause or "").split()).replace('"', "'")
    if len(words) > _QUOTE_MAX:
        words = words[:_QUOTE_MAX].rsplit(" ", 1)[0] + " ..."
    return f'{head} The quote says: "{words}"' if words else head


def statement_for(finding_type: str, payload: Mapping[str, Any]) -> str:
    """Build strictly price-free Finding.statement (<= 2 sentences; never money/amounts)."""
    bidder = payload.get("bidder_id") or "Package"
    if finding_type == "leveled_range":
        state_word = "open" if payload.get("range_open") else "closed"
        unp = payload.get("unpriced_line_count", 0)
        bstate = payload.get("bidder_state", "levelable")
        return (
            f"Bidder {bidder}: leveled range computed ({bstate}); "
            f"{unp} unpriced scope items keep range {state_word}."
        )
    if finding_type == "adjustment":
        line_id = payload.get("baseline_line_id")
        bucket = payload.get("bucket")
        basis = payload.get("plug_basis") or "unpriced"
        return (
            f"Bidder {bidder}: scope adjustment recorded for baseline line {line_id} "
            f"under {bucket} bucket ({basis})."
        )
    if finding_type == "commercial_risk":
        basis = payload.get("exposure_basis") or payload.get("severity_basis")
        how = {
            "unquantified": "its cost effect is not quantified",
            "class_default": "its cost effect is a default estimate for this equipment",
        }.get(str(basis), f"cost effect basis: {str(basis).replace('_', ' ')}")
        return f"Bidder {bidder}: {topic(payload.get('c_code'))} could change what you pay; {how}."
    if finding_type == "price_screen":
        outcome = "flagged for review" if payload.get("fired") else "within screen bounds"
        sample_n = payload.get("benchmark_n", 0)
        return (
            f"Bidder {bidder}: screen {payload.get('screen_id')} {outcome} "
            f"(benchmark sample n={sample_n})."
        )
    if finding_type == "arithmetic_conflict":
        return (
            f"Bidder {bidder}: arithmetic conflict ({payload.get('variant')}); "
            f"base range withheld pending reconciliation."
        )
    if finding_type == "ordering_statement":
        return f"Package commercial ordering status: {payload.get('ordering')}."
    if finding_type == "delivery_claim":
        lo = payload.get("delivery_weeks_low")
        hi = payload.get("delivery_weeks_high")
        cs = payload.get("delivery_clock_start")
        ce = payload.get("delivery_clock_end")
        firm = payload.get("delivery_firmness")
        return f"Bidder {bidder}: delivery claim {lo}-{hi} weeks ({cs} -> {ce}, {firm})."
    if finding_type == "validity_countdown":
        basis = payload.get("validity_day_basis")
        exp = payload.get("expired_at_award")
        return f"Bidder {bidder}: proposal validity basis={basis}, expired_at_award={exp}."
    if finding_type == "bid_intake":
        status = (
            "complete"
            if payload.get("intake_ok")
            else f"incomplete ({', '.join(payload.get('problems', []))})"
        )
        return f"Bidder {bidder}: bid intake {status}."
    if finding_type == "document_currency":
        return f"Document currency check ({bidder}): status={payload.get('status')}."
    if finding_type == "baseline_line":
        return (
            f"Baseline line {payload.get('baseline_line_id')} ({payload.get('spec_ref')}) "
            f"recorded from {payload.get('required_by')}."
        )
    if finding_type == "baseline_conflict":
        line_cnt = len(payload.get("baseline_line_ids", []))
        return f"Baseline conflict detected ({payload.get('variant')}) across {line_cnt} lines."
    if finding_type == "line_mapping":
        line_id = payload.get("baseline_line_id")
        st = payload.get("mapping_status")
        ag = payload.get("agreement")
        return f"Bidder {bidder}: baseline line {line_id} mapped as {st} (agreement {ag})."
    if finding_type in ("exclusion", "condition", "qualification"):
        return term_statement(
            str(bidder), payload.get("taxonomy_code"), str(payload.get("polarity")), None
        )
    if finding_type == "entity_unresolved":
        return f"Bidder {bidder}: legal entity unresolved ({payload.get('resolve_state')})."
    if finding_type == "possible_material_deviation":
        return (
            f"Bidder {bidder}: possible material deviation "
            f"({payload.get('source_rule')}, {payload.get('category')}) "
            f"under {payload.get('procurement_mode')} rules."
        )
    if finding_type == "injection_text":
        return (
            f"Bidder {bidder}: instruction-like document text quarantined "
            f"(pattern {payload.get('pattern_id')})."
        )
    if finding_type == "clarification_draft":
        return (
            f"Bidder {bidder}: clarification draft prepared "
            f"({payload.get('template_id')}, cg2_pass={payload.get('cg2_pass')})."
        )
    return f"Bidder {bidder}: {finding_type} recorded."


def statement_priced_for(finding_type: str, payload: Mapping[str, Any]) -> str | None:
    """Build price-bearing statement for `statement_priced` (stripped if no price_view)."""
    if finding_type == "leveled_range":
        ccy = payload.get("currency", "USD")
        lo = payload.get("leveled_low_amount")
        hi = payload.get("leveled_high_amount")
        return f"Bidder {payload.get('bidder_id')}: leveled range {ccy} {lo} to {hi}."
    if finding_type == "ordering_statement" and payload.get("statement_priced"):
        return str(payload["statement_priced"])
    return None
