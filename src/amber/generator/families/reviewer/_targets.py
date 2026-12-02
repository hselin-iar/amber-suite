"""Claim topics and seeded producer findings for the reviewer families.

Each producer kind maps to one real finding type; its payload is built as plain data with every
field the producer's model requires, so the tests can validate it with that model.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from amber.generator.families.reviewer._common import ProducerKind, SeededTarget, SpanRef
from amber.generator.names import company_name, model_number
from amber.generator.seed import rng

__all__ = ["PRODUCER_FAMILY", "PRODUCER_TYPE", "Topic", "make_topic", "producer_target"]

PRODUCER_TYPE: dict[str, str] = {
    "compliance_verdict": "verdict_compliant",
    "leveling_mapping": "line_mapping",
    "prequal_criterion": "criterion_result",
    "lead_time_quote": "quote_check",
}
PRODUCER_FAMILY: dict[str, str] = {
    "compliance_verdict": "requirement_offered_pair",
    "leveling_mapping": "bidder_line",
    "prequal_criterion": "vendor_criterion",
    "lead_time_quote": "item_quote",
}
_SCOPE_ITEMS = (
    "temporary power",
    "startup and commissioning",
    "concrete housekeeping pad",
    "seismic anchorage",
    "load bank testing",
)
_CONDITIONS: dict[str, tuple[str, ...]] = {
    "compliance_verdict": ("at 0.8 PF", "at 40 C ambient", "at 1000 m altitude", "(optional)"),
    "leveling_mapping": ("(optional)", "if ordered with the base package"),
    "prequal_criterion": (
        "with a per-occurrence sublimit",
        "excluding completed operations",
        "(optional endorsement)",
    ),
    "lead_time_quote": (
        "(optional expedite fee applies)",
        "if ordered by quarter end",
        "for stock units only",
    ),
}
_SIDE: dict[str, str] = {
    "compliance_verdict": "claim",
    "leveling_mapping": "bid",
    "prequal_criterion": "claim",
    "lead_time_quote": "quote",
}
_REQUIRED_SOURCE: dict[str, str] = {
    "compliance_verdict": "manufacturer datasheet",
    "leveling_mapping": "priced bid form",
    "prequal_criterion": "certificate of insurance",
    "lead_time_quote": "written quote",
}


@dataclass(frozen=True)
class Topic:
    """What a seeded target claims: `entity` has `attribute` equal to `value`."""

    producer: ProducerKind
    entity: str
    sibling: str
    attribute: str
    amount: int
    value: str
    other_value: str
    conditions: tuple[str, ...]
    required_source: str
    side: str

    @property
    def tag(self) -> str:
        return hashlib.sha256(f"{self.entity}|{self.attribute}".encode()).hexdigest()[:8].upper()

    @property
    def sentence(self) -> str:
        return f"{self.entity}: {self.attribute} {self.value}."


def make_topic(producer: ProducerKind, seed: int) -> Topic:
    r = rng(seed, "reviewer", "topic", producer)
    named = producer in ("leveling_mapping", "prequal_criterion")
    entity = company_name(seed, "entity") if named else model_number(seed, "entity")
    sibling = company_name(seed, "sibling") if named else model_number(seed, "sibling")
    match producer:
        case "compliance_verdict":
            amount = r.randrange(250, 2001, 50)
            attribute, value, other = (
                "continuous output rating",
                f"{amount} kW",
                f"{amount + 50} kW",
            )
        case "leveling_mapping":
            amount = 0
            attribute, value, other = r.choice(_SCOPE_ITEMS), "included", "excluded"
        case "prequal_criterion":
            amount = r.randrange(1, 6) * 1_000_000
            attribute, value, other = (
                "general liability aggregate limit",
                f"USD {amount:,}",
                f"USD {amount + 1_000_000:,}",
            )
        case "lead_time_quote":
            amount = r.randrange(8, 53)
            attribute, value, other = "lead time", f"{amount} weeks", f"{amount + 4} weeks"
    return Topic(
        producer=producer,
        entity=entity,
        sibling=sibling,
        attribute=attribute,
        amount=amount,
        value=value,
        other_value=other,
        conditions=_CONDITIONS[producer],
        required_source=_REQUIRED_SOURCE[producer],
        side=_SIDE[producer],
    )


def _payload(topic: Topic, document_id: str) -> dict[str, Any]:
    tag = topic.tag
    match topic.producer:
        case "compliance_verdict":
            return {
                "package_id": f"PKG-{tag}",
                "offered_key": f"OFR-{tag}",
                "pair_key": f"PAIR-{tag}",
                "requirement_id": f"REQ-{tag}",
                "requirement_set_id": f"RS-{tag}",
                "offered_item_id": f"ITEM-{tag}",
                "parameter": "continuous_output_kw",
                "operator": "ge",
                "required_value": topic.amount,
                "required_unit": "kW",
                "required_condition": {},
                "offered_value": topic.amount,
                "offered_unit": "kW",
                "verdict": "compliant",
                "safety_class": False,
                "must_check": False,
                "computation_id": f"CMP-{tag}",
                "reason": "offered value meets the requirement",
            }
        case "leveling_mapping":
            return {
                "package_id": f"PKG-{tag}",
                "bidder_id": f"BIDDER-{tag}",
                "baseline_line_id": f"BL-{tag}",
                "mapping_status": "included",
                "agreement": "bid line matches the baseline line",
            }
        case "prequal_criterion":
            return {
                "criteria_set_id": f"CS-{tag}",
                "company_id": f"CO-{tag}",
                "criterion_id": f"CRIT-{tag}",
                "template": "insurance_limit",
                "pqc_id": "PQC-INS-LIMIT",
                "criterion_status": "met",
                "observed_value": topic.amount,
                "threshold": topic.amount,
                "operator": ">=",
                "unit": "USD",
                "hard": True,
                "required": True,
            }
        case "lead_time_quote":
            return {
                "item_id": f"ITEM-{tag}",
                "quote_id": f"Q-{tag}",
                "quote_ref": {"document_id": document_id},
                "treated_as_tier": "T1_QUOTE",
                "lead_time_value": topic.amount,
                "lead_time_unit": "weeks",
                "day_type": "calendar",
                "clock_phrase_quote": None,
                "end_phrase_quote": None,
                "incoterm": None,
                "clock_start_event": "PO_PLACED",
                "clock_end_event": "DELIVERED_TO_SITE",
                "normalized_days": topic.amount * 7,
                "milestone_pair": {
                    "start_event": "PO_PLACED",
                    "end_event": "DELIVERED_TO_SITE",
                    "calendar": "CALENDAR_DAYS",
                },
                "missing_fields": [],
                "quote_date": None,
                "valid_until": None,
                "quote_age_days": None,
                "stale": False,
                "band_check": "no_class_pool",
            }


def _values(topic: Topic) -> list[tuple[str, Any]]:
    match topic.producer:
        case "compliance_verdict":
            return [("offered_value", topic.amount), ("offered_unit", "kW")]
        case "leveling_mapping":
            return [("mapping_status", "included")]
        case "prequal_criterion":
            return [("observed_value", topic.amount), ("unit", "USD")]
        case "lead_time_quote":
            return [("lead_time_value", topic.amount), ("lead_time_unit", "weeks")]


def producer_target(
    topic: Topic,
    spans: list[SpanRef],
    statement: str,
    *,
    payload: Mapping[str, Any] | None = None,
    values: list[tuple[str, Any]] | None = None,
) -> SeededTarget:
    """The seeded finding for `topic`; `payload` keys override the producer's defaults."""
    return SeededTarget(
        type=PRODUCER_TYPE[topic.producer],
        subject_family=PRODUCER_FAMILY[topic.producer],
        subject_ids={"entity": topic.entity, "attribute": topic.attribute},
        statement=statement,
        payload={**_payload(topic, spans[0].document_id), **(payload or {})},
        values=values if values is not None else _values(topic),
        spans=spans,
    )
