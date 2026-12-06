"""Local model serving facts (DOC3-private_deployment §P.3.11, §P.3.5 RT-05).

- `LlmServing`: readiness of `llama-server` (`GET /health`, then `/v1/health`) and its registry
  facts from `GET /props` (context size, chat format), checked against the `ModelEntry`.
- `ProbeFileWeights` (PD-14 `WeightsVerifier`): reads `/run/probes/llm.json` or `checker.json`
  (the service named by the entry's `base_url` host), written by `llm-entrypoint.sh` /
  `checker-entrypoint.sh` after they hashed the weights (probe schema v1).
- `ProbeHealth` (PD-13 `LocalHealth`): a cached poller; `healthy()` never does I/O.

The HTTP client is injected (12d passes the guarded one); this module opens no connection itself.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import urlsplit

from amber.core.contract.tasks.deployment import ModelEntry
from amber.core.ports import Clock

__all__ = [
    "LlmProps",
    "LlmServing",
    "ProbeFileWeights",
    "ProbeHealth",
    "ServingMismatch",
    "ServingNotReady",
    "check_ctx",
]

PROBE_SCHEMA = 1
"""Probe JSON schema version shared with `deploy/images/probe.sh` and `llm-entrypoint.sh`."""
WEIGHTS_SERVICES = ("llm", "checker")
"""Services whose probe carries a weights block. `llm`: sha256 of the model file. `checker`: the
sha256 of the manifest of the MiniCheck snapshot dir (`weights_manifest.py`), baked at build."""
GENERIC_CHAT_FORMAT = "Generic"
"""E21: llama.cpp's fallback format; the loop then uses JSON actions, not native tool calls."""
PROBE_MAX_AGE_S = 180.0
"""DOC3 §P.3.5 `posture.probe_max_age_s` default (estimate); 12d passes the rule-pack value."""
_ZERO_SHA = "0" * 64


class _Response(Protocol):
    @property
    def status_code(self) -> int: ...

    def json(self) -> Any: ...


class HttpGetter(Protocol):
    """The part of `httpx.AsyncClient` used here."""

    def get(self, url: str) -> Awaitable[_Response]: ...


class ServingNotReady(RuntimeError):
    """`llama-server` did not answer `/health` with 200 before the timeout."""


class ServingMismatch(ValueError):
    """The served model does not match its registry entry (or `/props` is unreadable)."""


@dataclass(frozen=True, slots=True)
class LlmProps:
    """Registry facts read from `GET /props`."""

    ctx_tokens: int
    chat_format: str | None
    chat_template: str | None
    build_info: str | None

    @property
    def json_action(self) -> bool:
        """Profile flag `tool_calls: json_action` (E21)."""
        return self.chat_format == GENERIC_CHAT_FORMAT


def _server_root(base_url: str) -> str:
    root = base_url.rstrip("/")
    return root.removesuffix("/v1")


def _str_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _parse_props(data: object) -> LlmProps:
    """Field names from the llama-server README; [VERIFY on the pinned build]."""
    if not isinstance(data, dict):
        raise ServingMismatch("props: not a JSON object")
    top = cast(dict[str, Any], data)
    raw_dgs = top.get("default_generation_settings")
    dgs = cast(dict[str, Any], raw_dgs) if isinstance(raw_dgs, dict) else {}
    raw_params = dgs.get("params")
    params = cast(dict[str, Any], raw_params) if isinstance(raw_params, dict) else {}
    n_ctx = dgs.get("n_ctx", top.get("n_ctx"))
    if not isinstance(n_ctx, int) or isinstance(n_ctx, bool) or n_ctx <= 0:
        raise ServingMismatch("props: no positive n_ctx")
    chat_format = next(
        (
            v
            for v in (
                _str_or_none(top.get("chat_format")),
                _str_or_none(dgs.get("chat_format")),
                _str_or_none(params.get("chat_format")),
            )
            if v is not None
        ),
        None,
    )
    return LlmProps(
        ctx_tokens=n_ctx,
        chat_format=chat_format,
        chat_template=_str_or_none(top.get("chat_template")),
        build_info=_str_or_none(top.get("build_info")),
    )


def check_ctx(entry: ModelEntry, props: LlmProps) -> None:
    """PD-17 budgets against `entry.ctx_tokens`; the server must serve at least that much."""
    if props.ctx_tokens < entry.ctx_tokens:
        raise ServingMismatch(
            f"{entry.alias}: server context {props.ctx_tokens} < configured {entry.ctx_tokens}"
        )


class LlmServing:
    """Readiness and registry facts of one `llama-server` (`base_url` as in the profile)."""

    def __init__(
        self,
        base_url: str,
        client: HttpGetter,
        *,
        poll_interval_s: float = 1.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._root = _server_root(base_url)
        self._client = client
        self._interval = poll_interval_s
        self._sleep = sleep
        self._monotonic = monotonic

    async def _ready_once(self) -> bool:
        response = await self._client.get(f"{self._root}/health")
        if response.status_code == 404:
            response = await self._client.get(f"{self._root}/v1/health")
        return response.status_code == 200

    async def wait_ready(self, timeout_s: float) -> None:
        """Poll until `/health` answers 200. Each attempt is bounded by the time left, and
        connection errors are retried until the deadline; an egress refusal (`PermissionError`)
        is raised at once."""
        deadline = self._monotonic() + timeout_s
        last_error: Exception | None = None
        while True:
            try:
                async with asyncio.timeout(max(deadline - self._monotonic(), 0)):
                    ready = await self._ready_once()
                if ready:
                    return
                last_error = None
            except PermissionError:
                raise
            except Exception as exc:  # transport errors of the injected client: retry
                last_error = exc
            if self._monotonic() >= deadline:
                raise ServingNotReady(
                    f"llm at {self._root} not ready after {timeout_s}s"
                ) from last_error
            await self._sleep(self._interval)

    async def props(self) -> LlmProps:
        response = await self._client.get(f"{self._root}/props")
        if response.status_code != 200:
            raise ServingMismatch(f"props: HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise ServingMismatch("props: not JSON") from exc
        return _parse_props(data)


def _normalise_sha(value: str) -> str:
    return value.removeprefix("sha256:").lower()


@dataclass(frozen=True, slots=True)
class _Weights:
    file: str
    size: int
    mtime: int
    sha256: str


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _read_probe(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return cast(dict[str, Any], data) if isinstance(data, dict) else None


def _probe_ts(probe: Mapping[str, Any]) -> datetime | None:
    raw = probe.get("ts")
    if not isinstance(raw, str):
        return None
    try:
        ts = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return ts if ts.tzinfo is not None else None


def _probe_weights(probe: Mapping[str, Any]) -> _Weights | None:
    raw = probe.get("weights")
    if not isinstance(raw, dict):
        return None
    w = cast(dict[str, Any], raw)
    file, size, mtime, sha, match = (w.get(k) for k in ("file", "size", "mtime", "sha256", "match"))
    if (
        match is not True
        or not isinstance(file, str)
        or not isinstance(sha, str)
        or not _is_int(size)
        or not _is_int(mtime)
    ):
        return None
    return _Weights(file=file, size=cast(int, size), mtime=cast(int, mtime), sha256=sha)


class ProbeFileWeights:
    """PD-14 `WeightsVerifier` over `<probe_dir>/<service>.json` (probe schema v1), where the
    service is the `base_url` host of the entry (`llm` or `checker`).

    `verified(alias)` is False when the entry is unknown, not LOCAL, not served by one of those, or
    carries the zero placeholder hash; when the probe is missing, unparseable, of another schema
    or service, older than `max_age_s` or dated in the future; when its weights block is absent,
    reports no match, names another file or hash; or when size or mtime differ from the first
    verified reading in this process. `probe.sh` re-stats the weights file every round, so that
    baseline catches a file changed while `llm` runs; it fails closed until `api` restarts (also
    after a legitimate, re-verified model swap).
    """

    def __init__(
        self,
        probe_dir: Path,
        entries: Sequence[ModelEntry],
        clock: Clock,
        max_age_s: float = PROBE_MAX_AGE_S,
    ) -> None:
        self._probe_dir = probe_dir
        self._entries: dict[str, ModelEntry] = {e.alias: e for e in entries}
        self._clock = clock
        self._max_age_s = max_age_s
        self._baseline: dict[str, tuple[str, int, int]] = {}
        self._lock = threading.Lock()

    def verified(self, alias: str) -> bool:
        return self.verified_hash(alias) is not None

    def verified_hash(self, alias: str) -> str | None:
        """`sha256:<hex>` as the probe reported it when `alias` verifies now, else None."""
        entry = self._entries.get(alias)
        if entry is None or entry.location != "LOCAL" or entry.weights_sha256 is None:
            return None
        service = urlsplit(entry.base_url).hostname
        if service not in WEIGHTS_SERVICES:
            return None
        expected = _normalise_sha(entry.weights_sha256)
        if expected == _ZERO_SHA:
            return None
        weights = self._fresh_weights(service)
        if weights is None or _normalise_sha(weights.sha256) != expected:
            return None
        if entry.file_name is not None and Path(weights.file).name != entry.file_name:
            return None
        stat = (weights.file, weights.size, weights.mtime)
        with self._lock:
            baseline = self._baseline.setdefault(alias, stat)
        return "sha256:" + _normalise_sha(weights.sha256) if baseline == stat else None

    def _fresh_weights(self, service: str) -> _Weights | None:
        probe = _read_probe(self._probe_dir / f"{service}.json")
        if probe is None:
            return None
        schema = probe.get("schema")
        if not _is_int(schema) or schema != PROBE_SCHEMA:
            return None
        if probe.get("service") != service:
            return None
        ts = _probe_ts(probe)
        if ts is None:
            return None
        age = (self._clock.now() - ts).total_seconds()
        if age < 0 or age > self._max_age_s:
            return None
        return _probe_weights(probe)


class ProbeHealth:
    """PD-13 `LocalHealth`: `poll()` GETs each service's health URL and caches the answer;
    `healthy(service)` reads the cache only. A service is healthy when its last poll answered
    200 no longer than `max_age_s` ago; never polled, unknown or stale is unhealthy."""

    def __init__(
        self,
        health_urls: Mapping[str, str],
        client: HttpGetter,
        clock: Clock,
        max_age_s: float = PROBE_MAX_AGE_S,
    ) -> None:
        self._urls = dict(health_urls)
        self._client = client
        self._clock = clock
        self._max_age_s = max_age_s
        self._state: dict[str, tuple[bool, datetime]] = {}
        self._lock = threading.Lock()

    async def poll(self) -> None:
        """One round over every service. A transport error marks that service unhealthy; an
        egress refusal (`PermissionError`) propagates (a wiring fault, not a health fact)."""
        for service, url in self._urls.items():
            try:
                ok = (await self._client.get(url)).status_code == 200
            except PermissionError:
                raise
            except Exception:  # transport errors of the injected client: unhealthy
                ok = False
            with self._lock:
                self._state[service] = (ok, self._clock.now())

    def healthy(self, service: str) -> bool:
        with self._lock:
            state = self._state.get(service)
        if state is None:
            return False
        ok, at = state
        age = (self._clock.now() - at).total_seconds()
        return ok and 0 <= age <= self._max_age_s
