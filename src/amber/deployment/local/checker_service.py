"""The `checker` CPU service (DOC3-private_deployment §P.3.11; DOC3-reviewer_challenger §P.12).

Wire format, shared with `core/llm/checker.py` and `tests/fakes/checker.py`:
`POST /v1/check {claim, evidence_text} -> 200 {label: "supported"|"unsupported", score}`,
`GET /health -> 200 {"status": "ok"}`, 422 on a bad body or Content-Length, 413 on an oversized
body, 404 for any other method or path (HEAD gets headers only), 500 when the scorer fails or
answers out of range.

Standalone: stdlib only, nothing from `amber` (an import-linter contract and a test enforce it),
so the checker image runs this file directly (`python checker_service.py`) beside MiniCheck. The
scorer is injectable; MiniCheck is imported lazily when the service starts.
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import os
import sys
import threading
from collections.abc import Callable, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Protocol, cast

__all__ = [
    "DRAIN_CAP_BYTES",
    "MAX_BODY_BYTES",
    "MiniCheckScorer",
    "Scorer",
    "handler_for",
    "main",
    "make_server",
    "respond",
]

MAX_BODY_BYTES = 1_048_576
"""Request bodies above 1 MiB are refused (413); a claim plus its evidence span is far smaller."""
DRAIN_CAP_BYTES = 8 * 1_048_576
"""An oversized body up to 8 MiB is read and discarded before the 413, so a TCP client reads the
reply instead of a reset; above that the connection is closed without draining."""
_DRAIN_CHUNK = 65_536
DEFAULT_PORT = 8081
DEFAULT_MODEL = "flan-t5-large"
DEFAULT_CACHE_DIR = "/models/minicheck"


class Scorer(Protocol):
    """`(claim, evidence_text) -> (pred_label, probability)`; pred_label 1 means supported."""

    def __call__(self, claim: str, evidence_text: str) -> tuple[int, float]: ...


class MiniCheckScorer:
    """MiniCheck README usage: `MiniCheck(model_name=..., cache_dir=...).score(docs, claims)`."""

    def __init__(self, model_name: str = DEFAULT_MODEL, cache_dir: str = DEFAULT_CACHE_DIR) -> None:
        module = importlib.import_module("minicheck.minicheck")
        self._model: Any = module.MiniCheck(model_name=model_name, cache_dir=cache_dir)

    def __call__(self, claim: str, evidence_text: str) -> tuple[int, float]:
        pred_label, raw_prob, _, _ = self._model.score(docs=[evidence_text], claims=[claim])
        return int(pred_label[0]), float(raw_prob[0])


Reply = tuple[int, dict[str, Any]]


def _error(status: int, message: str) -> Reply:
    return status, {"error": message}


def respond(method: str, path: str, body: bytes, scorer: Scorer) -> Reply:
    """The whole HTTP contract as a pure function (the handler only does the socket I/O)."""
    if method == "GET" and path == "/health":
        return 200, {"status": "ok"}
    if method != "POST" or path != "/v1/check":
        return _error(404, "not found")
    try:
        parsed: object = json.loads(body)
    except (ValueError, RecursionError):
        return _error(422, "body is not JSON")
    request = cast(dict[str, Any], parsed) if isinstance(parsed, dict) else {}
    claim, evidence = request.get("claim"), request.get("evidence_text")
    if not isinstance(claim, str) or not isinstance(evidence, str):
        return _error(422, "claim and evidence_text are required")
    try:
        pred_label, score = scorer(claim, evidence)
    except Exception as exc:  # the model failed: the client maps 5xx to a retryable outage
        return _error(500, f"scorer failed: {type(exc).__name__}")
    if not math.isfinite(score) or not 0.0 <= score <= 1.0:
        return _error(500, "scorer answered out of range")
    return 200, {"label": "supported" if pred_label == 1 else "unsupported", "score": score}


def handler_for(scorer: Scorer) -> type[BaseHTTPRequestHandler]:
    """A request handler bound to `scorer`; calls into the scorer are serialised."""
    lock = threading.Lock()

    def locked(claim: str, evidence_text: str) -> tuple[int, float]:
        with lock:
            return scorer(claim, evidence_text)

    class CheckerHandler(BaseHTTPRequestHandler):
        server_version = "amber-checker"
        sys_version = ""

        def _reply(self, reply: Reply) -> None:
            status, payload = reply
            data = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _drain(self, length: int) -> None:
            left = length
            while left > 0:
                chunk = self.rfile.read(min(left, _DRAIN_CHUNK))
                if not chunk:
                    return
                left -= len(chunk)

        def _body(self) -> bytes | Reply:
            raw = self.headers.get("Content-Length")
            if raw is None or not (raw.isascii() and raw.isdecimal()):
                self.close_connection = True
                return _error(422, "Content-Length required (decimal digits)")
            length = int(raw)
            if length > MAX_BODY_BYTES:
                if length <= DRAIN_CAP_BYTES:
                    self._drain(length)
                self.close_connection = True
                return _error(413, "body too large")
            return self.rfile.read(length)

        def _handle(self, method: str) -> None:
            path = self.path.split("?", 1)[0]
            body = b""
            if method == "POST" and path == "/v1/check":
                read = self._body()
                if not isinstance(read, bytes):
                    self._reply(read)
                    return
                body = read
            self._reply(respond(method, path, body, locked))

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def do_PUT(self) -> None:
            self._handle("PUT")

        def do_DELETE(self) -> None:
            self._handle("DELETE")

        def do_HEAD(self) -> None:
            self._handle("HEAD")

        def do_PATCH(self) -> None:
            self._handle("PATCH")

        def do_OPTIONS(self) -> None:
            self._handle("OPTIONS")

        def log_message(self, format: str, *args: Any) -> None:
            sys.stderr.write("checker: " + (format % args) + "\n")

    return CheckerHandler


def make_server(host: str, port: int, scorer: Scorer) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), handler_for(scorer))


def main(
    argv: Sequence[str] | None = None,
    load_scorer: Callable[[str, str], Scorer] = MiniCheckScorer,
) -> int:
    parser = argparse.ArgumentParser(description="amber checker service (MiniCheck)")
    parser.add_argument("--host", default="0.0.0.0")  # `core` is an internal network
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--model", default=os.environ.get("CHECKER_MODEL", DEFAULT_MODEL))
    parser.add_argument(
        "--cache-dir", default=os.environ.get("CHECKER_CACHE_DIR", DEFAULT_CACHE_DIR)
    )
    args = parser.parse_args(argv)
    scorer = load_scorer(args.model, args.cache_dir)
    server = make_server(args.host, args.port, scorer)
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
