"""Domain-event registry: `domain.<specialist_id>.<name>` payload schemas (DOC3-overall §3.9; R10b).

A specialist declares `DOMAIN_EVENTS = {"short_name": PayloadModel}` on its class; registering it
(`@register_specialist` does so on import) adds the `domain.<specialist_id>.` prefix here, so a
specialist can only ever fill its own namespace. Wire kinds are validated by `check_kind` /
`validate`: an undeclared domain kind is refused, and an emitter may only emit its own kinds.
The table itself is the locked `DOMAIN_EVENT_PAYLOADS` (L-9); this module is its only door.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel

from amber.core.contract.base import SpecialistId
from amber.core.contract.events import (
    CORE_EVENT_PAYLOADS,
    DOMAIN_EVENT_PAYLOADS,
    register_domain_events,
)

__all__ = [
    "DOMAIN_PREFIX",
    "UnknownEventKind",
    "check_kind",
    "declared",
    "kind_for",
    "register",
    "validate",
]

DOMAIN_PREFIX = "domain."


class UnknownEventKind(ValueError):
    """The kind is neither a core kind nor a registered domain kind, or it belongs to another
    specialist's namespace."""


def kind_for(specialist_id: SpecialistId, short_name: str) -> str:
    return f"{DOMAIN_PREFIX}{specialist_id}.{short_name}"


def register(specialist_id: SpecialistId, events: Mapping[str, type[BaseModel]]) -> list[str]:
    """Register short names under the specialist's own namespace; returns the wire kinds.

    A key that is not a short name (for instance `domain.other.x` or `other.x`) is refused, so
    no specialist can register into another one's namespace (R10b).
    """
    for name in events:
        if "." in name:
            raise UnknownEventKind(
                f"{specialist_id} may register short names only, not {name!r} (R10b)"
            )
    register_domain_events(specialist_id, events)
    return [kind_for(specialist_id, name) for name in events]


def declared(specialist_id: SpecialistId) -> list[str]:
    prefix = kind_for(specialist_id, "")
    return sorted(k for k in DOMAIN_EVENT_PAYLOADS if k.startswith(prefix))


def check_kind(kind: str, *, emitter: SpecialistId | None = None) -> type[BaseModel]:
    """The payload model for `kind`. A domain kind must be registered and, when an emitter is
    named, must sit in that emitter's namespace (the coordinator, `emitter=None`, emits core
    kinds only)."""
    if kind.startswith(DOMAIN_PREFIX):
        if emitter is None:
            raise UnknownEventKind(f"the coordinator does not emit domain kinds ({kind!r})")
        if not kind.startswith(kind_for(emitter, "")):
            raise UnknownEventKind(f"{emitter} cannot emit {kind!r}: another namespace")
        model = DOMAIN_EVENT_PAYLOADS.get(kind)
        if model is None:
            raise UnknownEventKind(f"domain event {kind!r} is not declared")
        return model
    model = CORE_EVENT_PAYLOADS.get(kind)
    if model is None:
        raise UnknownEventKind(f"unknown event kind {kind!r}")
    return model


def validate(
    kind: str, payload: Mapping[str, Any] | BaseModel, *, emitter: SpecialistId | None = None
) -> dict[str, Any]:
    """Check the kind and validate the payload; returns the JSON-ready payload dict."""
    model = check_kind(kind, emitter=emitter)
    body: dict[str, Any] = (
        payload.model_dump(mode="json") if isinstance(payload, BaseModel) else dict(payload)
    )
    model.model_validate(body)
    return body
