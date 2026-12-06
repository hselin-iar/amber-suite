"""L-8 decision payload registry, L-9 payload validation and domain events (R10b), price fields."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from amber.core.contract import (
    DECISION_PAYLOADS,
    PRICE_FIELDS,
    DecisionKind,
    HumanDecision,
    PriceFieldSpec,
    RunEvent,
    StrictModel,
    register_decision_payload,
    register_domain_events,
    register_price_fields,
)
from amber.core.contract.events import DOMAIN_EVENT_PAYLOADS


class _LinkPayload(StrictModel):
    item_id: str


class _ChannelStats(BaseModel):
    hits: int


@pytest.fixture(autouse=True)
def _clean_registries() -> Iterator[None]:  # pyright: ignore[reportUnusedFunction]
    decisions, domain, prices = (
        dict(DECISION_PAYLOADS),
        dict(DOMAIN_EVENT_PAYLOADS),
        dict(PRICE_FIELDS),
    )
    # Start from an empty decision registry: a specialist contract module imported by another
    # test may already own a kind this file registers (B5 owns LINK_CONFIRMATION).
    DECISION_PAYLOADS.clear()
    yield
    DECISION_PAYLOADS.clear()
    DECISION_PAYLOADS.update(decisions)
    DOMAIN_EVENT_PAYLOADS.clear()
    DOMAIN_EVENT_PAYLOADS.update(domain)
    PRICE_FIELDS.clear()
    PRICE_FIELDS.update(prices)


def _decision(kind: DecisionKind, decision: dict[str, Any]) -> HumanDecision:
    return HumanDecision(
        decision_id="d",
        kind=kind,
        subject_ref="s",
        subject_hash="h",
        decided_by="human:1",
        decided_at=datetime(2026, 11, 28, tzinfo=UTC),
        decision=decision,
        reasons=["r"],
    )


def test_registered_decision_payload_is_validated() -> None:
    register_decision_payload(DecisionKind.LINK_CONFIRMATION, _LinkPayload)
    assert _decision(DecisionKind.LINK_CONFIRMATION, {"item_id": "I-1"}).payload() == _LinkPayload(
        item_id="I-1"
    )
    with pytest.raises(ValidationError):
        _decision(DecisionKind.LINK_CONFIRMATION, {"item": "I-1"})


def test_unregistered_kind_keeps_free_form_payload() -> None:
    assert _decision(DecisionKind.AWARD_NOTE, {"note": "x"}).payload() == {"note": "x"}


def test_a_kind_cannot_get_a_second_payload_model() -> None:
    register_decision_payload(DecisionKind.AWARD_NOTE, _LinkPayload)
    with pytest.raises(ValueError, match="already has payload"):
        register_decision_payload(DecisionKind.AWARD_NOTE, _ChannelStats)


def _event(kind: str, payload: dict[str, Any]) -> RunEvent:
    return RunEvent(
        event_id="ev",
        seq=1,
        run_id="r",
        request_id="q",
        correlation_id="c",
        parent_run_id=None,
        span_id="s",
        parent_span_id=None,
        node_id=None,
        edge_id=None,
        specialist=None,
        step_id=None,
        ts=datetime(2026, 11, 28, tzinfo=UTC),
        kind=kind,
        payload=payload,
        payload_hash="h",
        actor="system",
        scope_id="scope",
    )


def test_core_event_payload_is_validated() -> None:
    assert _event("run.finished", {"status": "complete"}).payload == {"status": "complete"}
    with pytest.raises(ValidationError):
        _event("run.finished", {"status": "won"})


def test_domain_events_get_the_prefix_and_reject_namespaced_keys() -> None:
    register_domain_events("vendor_discovery", {"channel_stats": _ChannelStats})
    assert "domain.vendor_discovery.channel_stats" in DOMAIN_EVENT_PAYLOADS
    _event("domain.vendor_discovery.channel_stats", {"hits": 3})
    with pytest.raises(ValidationError):
        _event("domain.vendor_discovery.channel_stats", {"hits": "many"})
    with pytest.raises(ValueError, match="short name"):
        register_domain_events("vendor_discovery", {"domain.bid_leveling.x": _ChannelStats})


def test_unknown_event_kind_is_kept_unvalidated() -> None:
    assert _event("domain.lead_time_prediction.unregistered", {"a": 1}).payload == {"a": 1}


def test_price_fields_register_once() -> None:
    spec = PriceFieldSpec(finding_type="bid_leveling.line_total", value_fields=("total",))
    register_price_fields(spec)
    register_price_fields(spec)
    assert PRICE_FIELDS["bid_leveling.line_total"] is spec
    with pytest.raises(ValueError, match="already registered"):
        register_price_fields(PriceFieldSpec(finding_type="bid_leveling.line_total"))
