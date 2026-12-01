"""Recorded replays for `fixtures/llm/<specialist>/<name>.json` (DOC4 A5, SP3).

Replays work at the HTTP layer, under the egress guard: the gateway, the adapter and the SDK run
for real, and only the model's wire answer comes from the file, so a replay yields the same
`ChatResult` the recorded run did. Requests are matched in order on method, path and JSON body.
Headers are never stored (no keys); the host is not stored (base_url differs per machine).

File format `amber.llm.replay/1`:
`{"format", "specialist", "name", "interactions": [{"request": {"method", "path", "body"},
"response": {"status", "content_type", "body"}}]}`. Replays are recorded, never hand-written.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import httpx

__all__ = ["FORMAT", "RecordingTransport", "ReplayMismatch", "ReplayTransport"]

FORMAT = "amber.llm.replay/1"


class ReplayMismatch(AssertionError):
    """The run asked for something the recording does not hold. Re-record; never edit the file."""


def _decode(content: bytes) -> Any:
    if not content:
        return None
    try:
        return json.loads(content)
    except ValueError:
        return content.decode("utf-8", errors="replace")


def _encode(body: Any) -> bytes:
    if body is None:
        return b""
    if isinstance(body, str):
        return body.encode()
    return json.dumps(body).encode()


def _request_record(request: httpx.Request, content: bytes) -> dict[str, Any]:
    return {"method": request.method, "path": request.url.path, "body": _decode(content)}


class RecordingTransport(httpx.AsyncBaseTransport):
    """Passes requests to `inner` and keeps each exchange for `save()`."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner
        self.interactions: list[dict[str, Any]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        content = await request.aread()
        response = await self._inner.handle_async_request(request)
        body = await response.aread()
        self.interactions.append(
            {
                "request": _request_record(request, content),
                "response": {
                    "status": response.status_code,
                    "content_type": response.headers.get("content-type"),
                    "body": _decode(body),
                },
            }
        )
        return httpx.Response(response.status_code, headers=response.headers, content=body)

    def save(self, path: Path, *, specialist: str, name: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "format": FORMAT,
            "specialist": specialist,
            "name": name,
            "interactions": self.interactions,
        }
        path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


class ReplayTransport(httpx.AsyncBaseTransport):
    """Answers each request with the next recorded response, after checking it matches."""

    def __init__(self, interactions: list[dict[str, Any]], *, source: str = "<memory>") -> None:
        self._interactions = interactions
        self._next = 0
        self._source = source

    @classmethod
    def load(cls, path: Path) -> ReplayTransport:
        data = cast(dict[str, Any], json.loads(path.read_text()))
        if data.get("format") != FORMAT:
            raise ReplayMismatch(f"{path}: format {data.get('format')!r}, expected {FORMAT}")
        return cls(cast(list[dict[str, Any]], data["interactions"]), source=str(path))

    @property
    def remaining(self) -> int:
        return len(self._interactions) - self._next

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        actual = _request_record(request, await request.aread())
        if self._next >= len(self._interactions):
            raise ReplayMismatch(
                f"{self._source}: no recorded interaction left for "
                f"{actual['method']} {actual['path']}"
            )
        recorded = self._interactions[self._next]
        expected = cast(dict[str, Any], recorded["request"])
        if actual != expected:
            raise ReplayMismatch(
                f"{self._source}: interaction {self._next} differs: {_diff(expected, actual)}"
            )
        self._next += 1
        response = cast(dict[str, Any], recorded["response"])
        headers = {"content-type": response["content_type"]} if response.get("content_type") else {}
        return httpx.Response(
            response["status"], headers=headers, content=_encode(response["body"])
        )


def _diff(expected: dict[str, Any], actual: dict[str, Any]) -> str:
    parts = [
        f"{k} {expected[k]!r} != {actual[k]!r}"
        for k in ("method", "path")
        if expected[k] != actual[k]
    ]
    exp_body, act_body = expected.get("body"), actual.get("body")
    if exp_body != act_body:
        if isinstance(exp_body, dict) and isinstance(act_body, dict):
            exp = cast(dict[str, Any], exp_body)
            act = cast(dict[str, Any], act_body)
            keys = sorted(k for k in exp.keys() | act.keys() if exp.get(k) != act.get(k))
            parts.append("body keys differ: " + ", ".join(keys))
        else:
            parts.append("body differs")
    return "; ".join(parts)
