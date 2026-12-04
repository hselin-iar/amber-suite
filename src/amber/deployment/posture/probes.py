"""Fact files: `/run/probes/<service>.json` (container self-probes, schema v1, written by
`deploy/images/probe.sh` / `llm-entrypoint.sh`) and the shared freshness rule (§P.3.5, T-6).

A fact file is `fresh` when it parses, passes its schema check, carries a `ts` (ISO-8601 UTC)
not in the future and no older than the max age; `stale` when only the age fails; `invalid`
(forged or corrupt) when the JSON, the schema or the timestamp fails; `missing` when absent.
Only `fresh` facts may pass a check.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal, cast

__all__ = [
    "PROBE_SCHEMA",
    "PROBE_SERVICES",
    "ROUTE_TABLE",
    "FactFile",
    "FactState",
    "any_stale",
    "api_default_route",
    "api_route_table",
    "earliest",
    "read_fact_file",
    "read_probe",
]

PROBE_SCHEMA: Final = 1
PROBE_SERVICES: Final = ("llm", "checker")
"""Probe writers in `deploy/private.yml` (no parser container: A-DP-3 fallback, 12c)."""

ROUTE_TABLE: Final = Path("/proc/net/route")
"""`api`'s own route table (§P.3.5 RT-02: api probes in-process)."""

_PROBE_BOOLS: Final = ("default_route", "egress_unreachable", "dns_blocked", "ok")

FactState = Literal["fresh", "stale", "missing", "invalid"]


@dataclass(frozen=True)
class FactFile:
    name: str
    """File name only (never a host path: it enters cited artefact text)."""
    state: FactState
    data: Mapping[str, Any] = field(default_factory=dict[str, Any])
    """The parsed object when fresh or stale; empty otherwise."""
    fresh_until: datetime | None = None

    @property
    def fresh(self) -> bool:
        return self.state == "fresh"


def _ts(raw: object) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo is not None else None


def read_fact_file(
    path: Path,
    *,
    now: datetime,
    max_age_s: float,
    valid: Callable[[Mapping[str, Any]], bool],
) -> FactFile:
    name = path.name
    try:
        raw: Any = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return FactFile(name, "missing")
    except (OSError, ValueError):
        return FactFile(name, "invalid")
    if not isinstance(raw, dict):
        return FactFile(name, "invalid")
    data = cast("dict[str, Any]", raw)
    ts = _ts(data.get("ts"))
    if ts is None or not valid(data):
        return FactFile(name, "invalid")
    age = (now - ts).total_seconds()
    if age < 0:
        return FactFile(name, "invalid")
    fresh_until = ts + timedelta(seconds=max_age_s)
    return FactFile(name, "fresh" if age <= max_age_s else "stale", data, fresh_until)


def _probe_valid(service: str) -> Callable[[Mapping[str, Any]], bool]:
    def valid(data: Mapping[str, Any]) -> bool:
        schema = data.get("schema")
        if isinstance(schema, bool) or schema != PROBE_SCHEMA or data.get("service") != service:
            return False
        if any(k in data and not isinstance(data[k], bool) for k in _PROBE_BOOLS):
            return False
        env = data.get("env_present", {})
        if not isinstance(env, dict):
            return False
        return all(isinstance(v, bool) for v in cast("dict[str, Any]", env).values())

    return valid


def read_probe(probe_dir: Path, service: str, *, now: datetime, max_age_s: float) -> FactFile:
    return read_fact_file(
        probe_dir / f"{service}.json", now=now, max_age_s=max_age_s, valid=_probe_valid(service)
    )


def earliest(files: list[FactFile]) -> datetime | None:
    """The earliest `fresh_until` of the files; None when any file had no usable timestamp."""
    stamps = [f.fresh_until for f in files]
    if not stamps or any(s is None for s in stamps):
        return None
    return min(cast("list[datetime]", stamps))


def any_stale(files: list[FactFile]) -> bool:
    return any(f.state == "stale" for f in files)


def api_route_table(path: Path = ROUTE_TABLE) -> str | None:
    """`api`'s route table text; None when the file is absent or unreadable (non-Linux)."""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def api_default_route(table: str | None) -> bool | None:
    """True when a route row has destination `00000000`; None when the table is unavailable
    or has no header (unknown posture)."""
    if table is None:
        return None
    lines = table.splitlines()
    if not lines or lines[0].split()[:2] != ["Iface", "Destination"]:
        return None
    return any(len(cols) > 1 and cols[1] == "00000000" for cols in (ln.split() for ln in lines[1:]))
