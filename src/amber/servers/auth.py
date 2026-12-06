"""API keys and roles; sets `Request.access` server-side (DOC3-overall §3.10; CR-bid_leveling-01).

A caller is identified by an API key (`Authorization: Bearer <key>` or `X-API-Key: <key>`). The
key maps to a `Principal`: who it is, its roles (`caller`, `viewer`, `operator`, named-human
roles) and whether it may see prices. `access_for(principal)` is the only source of the
`Access` the coordinator receives; whatever a caller puts in `request.access` is ignored.
Keys are compared by SHA-256 digest, never stored or logged in clear.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from amber.core.contract.envelope import Access

__all__ = [
    "API_KEYS_ENV",
    "ROLE_HUMAN",
    "ApiKeys",
    "AuthError",
    "Principal",
    "access_for",
    "bind_caller",
    "key_from_headers",
]

ROLE_HUMAN = "human"
API_KEYS_ENV = "AMBER_API_KEYS"
"""JSON object mapping key sha256 to `{caller, roles, price_view, human?}`."""
_HUMAN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")
"""Same pattern as `amber-deploy approve --by` (`amber.deployment.cli._NAME`)."""


class AuthError(PermissionError):
    def __init__(self, message: str, *, status: int) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Principal:
    caller: str
    roles: tuple[str, ...]
    price_view: bool = False
    human: str | None = None
    """Named human id, for `human:<id>` actors on controls and decisions."""

    @property
    def actor(self) -> str:
        return f"human:{self.human}" if self.human else f"caller:{self.caller}"

    def require(self, role: str) -> None:
        if role not in self.roles:
            raise AuthError(f"{self.caller} lacks the {role!r} role", status=403)


def access_for(principal: Principal) -> Access:
    return Access(roles=list(principal.roles), price_view=principal.price_view)


def bind_caller(body: dict[str, Any], principal: Principal) -> dict[str, Any]:
    """`Request.caller` is the authenticated caller, whatever the body says (like `access`).
    The coordinator alone sets it to the parent specialist on a follow-up run (R10)."""
    return {**body, "caller": principal.caller}


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


@dataclass
class ApiKeys:
    by_digest: dict[str, Principal] = field(default_factory=lambda: {})

    @classmethod
    def from_plain(cls, keys: Mapping[str, Principal]) -> ApiKeys:
        """Tests and the demo: {plain key: principal}."""
        return cls({_digest(k): p for k, p in keys.items()})

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ApiKeys:
        raw = (env if env is not None else os.environ).get(API_KEYS_ENV, "{}")
        table: dict[str, dict[str, object]] = json.loads(raw)
        out: dict[str, Principal] = {}
        for digest, spec in table.items():
            raw_roles: object = spec.get("roles", [])
            roles = (
                tuple(str(r) for r in cast(list[object], raw_roles))
                if isinstance(raw_roles, list)
                else ()
            )
            raw_human: object = spec.get("human")
            if raw_human is not None and not (
                isinstance(raw_human, str) and _HUMAN_NAME.fullmatch(raw_human)
            ):
                raise ValueError(
                    f"{API_KEYS_ENV}: `human` must be a name matching {_HUMAN_NAME.pattern}"
                )
            human = raw_human
            if human is not None and ROLE_HUMAN not in roles:
                roles = (*roles, ROLE_HUMAN)
            out[digest] = Principal(
                caller=str(spec["caller"]),
                roles=roles,
                price_view=spec.get("price_view") is True,
                human=human,
            )
        return cls(out)

    def authenticate(self, key: str | None) -> Principal:
        if not key:
            raise AuthError("missing API key", status=401)
        wanted = _digest(key)
        for digest, principal in self.by_digest.items():
            if hmac.compare_digest(digest, wanted):
                return principal
        raise AuthError("unknown API key", status=401)


def key_from_headers(headers: Mapping[str, str] | Sequence[tuple[str, str]]) -> str | None:
    items = headers.items() if isinstance(headers, Mapping) else headers
    lowered = {k.lower(): v for k, v in items}
    auth = lowered.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return lowered.get("x-api-key") or None
