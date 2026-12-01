"""Domain-event registry (DOC3-overall §3.9 testing; ruling R10b)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pydantic import BaseModel, ValidationError

from amber.core.contract.events import DOMAIN_EVENT_PAYLOADS
from amber.core.events import domain
from amber.core.events.domain import UnknownEventKind


class Tick(BaseModel):
    n: int


@pytest.fixture(autouse=True)
def clean() -> Iterator[None]:
    before = dict(DOMAIN_EVENT_PAYLOADS)
    yield
    DOMAIN_EVENT_PAYLOADS.clear()
    DOMAIN_EVENT_PAYLOADS.update(before)


def test_the_registry_adds_the_prefix() -> None:
    kinds = domain.register("lead_time_prediction", {"tick": Tick})
    assert kinds == ["domain.lead_time_prediction.tick"]
    assert domain.declared("lead_time_prediction") == ["domain.lead_time_prediction.tick"]
    model = domain.check_kind("domain.lead_time_prediction.tick", emitter="lead_time_prediction")
    assert model is Tick


def test_an_undeclared_domain_kind_is_rejected() -> None:
    with pytest.raises(UnknownEventKind, match="not declared"):
        domain.validate("domain.lead_time_prediction.nope", {}, emitter="lead_time_prediction")


def test_registering_into_another_namespace_is_refused() -> None:
    with pytest.raises(UnknownEventKind, match="short names only"):
        domain.register("lead_time_prediction", {"domain.bid_leveling.tick": Tick})
    with pytest.raises(UnknownEventKind, match="short names only"):
        domain.register("lead_time_prediction", {"bid_leveling.tick": Tick})
    assert "domain.bid_leveling.tick" not in DOMAIN_EVENT_PAYLOADS


def test_emitting_another_specialists_kind_is_refused() -> None:
    domain.register("bid_leveling", {"tick": Tick})
    with pytest.raises(UnknownEventKind, match="another namespace"):
        domain.validate("domain.bid_leveling.tick", {"n": 1}, emitter="lead_time_prediction")


def test_the_coordinator_emits_core_kinds_only() -> None:
    domain.register("bid_leveling", {"tick": Tick})
    with pytest.raises(UnknownEventKind):
        domain.validate("domain.bid_leveling.tick", {"n": 1})
    with pytest.raises(UnknownEventKind, match="unknown event kind"):
        domain.validate("run.exploded", {})
    assert domain.validate("run.finished", {"status": "complete"}) == {"status": "complete"}


def test_payloads_are_validated() -> None:
    domain.register("bid_leveling", {"tick": Tick})
    with pytest.raises(ValidationError):
        domain.validate("domain.bid_leveling.tick", {"n": "many"}, emitter="bid_leveling")
