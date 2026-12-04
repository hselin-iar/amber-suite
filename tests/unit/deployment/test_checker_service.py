"""`deployment/local/checker_service.py` (A12 12c): the `checker` HTTP contract, parity with
`tests/fakes/checker.py`, the real handler over a Unix socket (the suite blocks TCP connects), the
core `CheckerClient` against it, and the standalone rule (nothing from `amber`)."""

from __future__ import annotations

import ast
import json
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import types
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import httpx
import pytest

from amber.core.contract.tasks.deployment import ModelEntry
from amber.core.llm.checker import CheckerClient, CheckOutcome
from amber.deployment.local import checker_service
from amber.deployment.local.checker_service import (
    MAX_BODY_BYTES,
    MiniCheckScorer,
    handler_for,
    respond,
)
from tests.fakes.checker import FakeChecker

SOURCE = Path(checker_service.__file__)


def constant(label: int = 1, score: float = 0.9) -> Any:
    def scorer(claim: str, evidence_text: str) -> tuple[int, float]:
        return label, score

    return scorer


def body(data: object) -> bytes:
    return json.dumps(data).encode("utf-8")


# --- respond(): the contract -------------------------------------------------------------------


def test_health_is_ok() -> None:
    assert respond("GET", "/health", b"", constant()) == (200, {"status": "ok"})


def test_supported_and_unsupported_answers_validate_as_check_outcome() -> None:
    request = body({"claim": "c", "evidence_text": "e"})
    for label, score, expected in ((1, 0.93, "supported"), (0, 0.12, "unsupported")):
        status, payload = respond("POST", "/v1/check", request, constant(label, score))
        assert status == 200
        outcome = CheckOutcome.model_validate(payload)
        assert (outcome.label, outcome.score) == (expected, score)


def test_scorer_receives_claim_and_evidence() -> None:
    seen: list[tuple[str, str]] = []

    def scorer(claim: str, evidence_text: str) -> tuple[int, float]:
        seen.append((claim, evidence_text))
        return 1, 1.0

    respond("POST", "/v1/check", body({"claim": "C", "evidence_text": "E", "x": 1}), scorer)
    assert seen == [("C", "E")]


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/v1/check"), ("POST", "/health"), ("POST", "/v1/other"), ("DELETE", "/v1/check")],
)
def test_other_methods_and_paths_are_404(method: str, path: str) -> None:
    assert respond(method, path, b"", constant())[0] == 404


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"{not json",
        body([1, 2]),
        body({"claim": "c"}),
        body({"evidence_text": "e"}),
        body({"claim": 1, "evidence_text": "e"}),
        body({"claim": "c", "evidence_text": None}),
    ],
)
def test_bad_bodies_are_422(raw: bytes) -> None:
    status, payload = respond("POST", "/v1/check", raw, constant())
    assert status == 422
    assert "error" in payload


def test_scorer_failure_is_500_without_the_message() -> None:
    def scorer(claim: str, evidence_text: str) -> tuple[int, float]:
        raise RuntimeError("secret detail")

    status, payload = respond(
        "POST", "/v1/check", body({"claim": "c", "evidence_text": "e"}), scorer
    )
    assert status == 500
    assert "secret detail" not in payload["error"]


@pytest.mark.parametrize("score", [-0.01, 1.01, float("nan"), float("inf")])
def test_out_of_range_score_is_500(score: float) -> None:
    request = body({"claim": "c", "evidence_text": "e"})
    assert respond("POST", "/v1/check", request, constant(1, score))[0] == 500


# --- parity with the fake ----------------------------------------------------------------------


def fake_backed_scorer(fake: FakeChecker) -> Any:
    """Scores with the fake's own rule, so status codes and bodies must be identical."""

    def scorer(claim: str, evidence_text: str) -> tuple[int, float]:
        with httpx.Client(transport=fake.transport()) as http:
            answer = http.post(
                "http://checker:8081/v1/check",
                json={"claim": claim, "evidence_text": evidence_text},
            ).json()
        return (1 if answer["label"] == "supported" else 0), answer["score"]

    return scorer


PARITY_CASES: list[tuple[str, str, bytes]] = [
    (
        "POST",
        "/v1/check",
        body({"claim": "steel beam grade", "evidence_text": "grade of steel beam"}),
    ),
    ("POST", "/v1/check", body({"claim": "steel beam grade 50", "evidence_text": "steel beam"})),
    ("POST", "/v1/check", body({"claim": "", "evidence_text": ""})),
    ("POST", "/v1/check", body({"claim": "c"})),
    ("POST", "/v1/check", body({"claim": 3, "evidence_text": "e"})),
    ("GET", "/v1/check", b""),
    ("POST", "/v1/other", body({"claim": "c", "evidence_text": "e"})),
]


@pytest.mark.parametrize(("method", "path", "raw"), PARITY_CASES)
def test_contract_parity_with_the_fake(method: str, path: str, raw: bytes) -> None:
    fake = FakeChecker()
    with httpx.Client(transport=fake.transport()) as http:
        expected = http.request(method, f"http://checker:8081{path}", content=raw)
    status, payload = respond(method, path, raw, fake_backed_scorer(FakeChecker()))
    assert status == expected.status_code
    if status == 200:
        assert payload == expected.json()


# --- the real handler over a Unix socket -------------------------------------------------------


class _UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


@pytest.fixture
def sock_path(tmp_path: Path) -> Iterator[Path]:
    path = tmp_path / "c.sock"
    if len(str(path)) < 100:  # AF_UNIX path limit (104 on macOS)
        yield path
        return
    with tempfile.TemporaryDirectory(dir="/tmp") as short:
        yield Path(short) / "c.sock"


@pytest.fixture
def server(sock_path: Path) -> Iterator[Path]:
    handler: type[BaseHTTPRequestHandler] = handler_for(constant(1, 0.75))
    srv = _UnixHTTPServer(str(sock_path), handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield sock_path
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def test_handler_serves_check_and_health(server: Path) -> None:
    with httpx.Client(transport=httpx.HTTPTransport(uds=str(server))) as http:
        health = http.get("http://checker:8081/health")
        check = http.post(
            "http://checker:8081/v1/check?x=1", json={"claim": "c", "evidence_text": "e"}
        )
        missing = http.get("http://checker:8081/nope")
        bad = http.post("http://checker:8081/v1/check", content=b"{")
    assert (health.status_code, health.json()) == (200, {"status": "ok"})
    assert check.status_code == 200
    assert check.headers["content-type"] == "application/json"
    assert CheckOutcome.model_validate_json(check.content) == CheckOutcome(
        label="supported", score=0.75
    )
    assert missing.status_code == 404
    assert bad.status_code == 422


def test_handler_refuses_an_oversized_body(server: Path) -> None:
    with httpx.Client(transport=httpx.HTTPTransport(uds=str(server))) as http:
        response = http.post("http://checker:8081/v1/check", content=b"x" * (MAX_BODY_BYTES + 1))
    assert response.status_code == 413


def test_handler_requires_content_length(server: Path) -> None:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as raw:
        raw.connect(str(server))
        raw.sendall(b"POST /v1/check HTTP/1.0\r\nHost: checker\r\n\r\n")
        reply = raw.recv(4096)
    assert reply.startswith(b"HTTP/1.0 422")


@pytest.mark.asyncio
async def test_core_checker_client_reads_the_real_service(server: Path) -> None:
    entry = ModelEntry.model_validate(
        {
            "alias": "checker",
            "location": "LOCAL",
            "provider": "minicheck",
            "base_url": "http://checker:8081",
            "model_id": "syn-checker",
            "weights_sha256": "sha256:" + "c" * 64,
            "ctx_tokens": 512,
            "licence": "MIT",
            "decision_ref": "syn",
            "basis": "synthetic",
        }
    )

    def get_http_client(caller: str, purpose: str) -> httpx.AsyncClient:
        assert purpose == "checker.check"
        return httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=str(server)))

    outcome = await CheckerClient(get_http_client).check(entry, "c", "e", caller="reviewer")
    assert outcome == CheckOutcome(label="supported", score=0.75)


# --- MiniCheck adapter -------------------------------------------------------------------------


def test_minicheck_scorer_uses_the_readme_api(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, Any] = {}

    class FakeMiniCheck:
        def __init__(self, *, model_name: str, cache_dir: str) -> None:
            calls["init"] = (model_name, cache_dir)

        def score(self, *, docs: list[str], claims: list[str]) -> tuple[Any, ...]:
            calls["score"] = (docs, claims)
            return [1], [0.875], None, None

    package = types.ModuleType("minicheck")
    module = types.ModuleType("minicheck.minicheck")
    module.MiniCheck = FakeMiniCheck  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "minicheck", package)
    monkeypatch.setitem(sys.modules, "minicheck.minicheck", module)

    scorer = MiniCheckScorer()
    assert scorer("the claim", "the evidence") == (1, 0.875)
    assert calls == {
        "init": ("flan-t5-large", "/models/minicheck"),
        "score": (["the evidence"], ["the claim"]),
    }


# --- standalone ----------------------------------------------------------------------------------


def test_source_imports_nothing_from_amber() -> None:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative import in a standalone file"
            modules.append(node.module or "")
    assert modules
    assert not [m for m in modules if m == "amber" or m.startswith("amber.")]


def test_file_runs_standalone_without_loading_amber(tmp_path: Path) -> None:
    probe = (
        "import runpy, sys\n"
        f"runpy.run_path({str(SOURCE)!r}, run_name='checker_standalone')\n"
        "loaded = [m for m in sys.modules if m == 'amber' or m.startswith('amber.')]\n"
        "assert not loaded, loaded\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", probe],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    helped = subprocess.run(
        [sys.executable, "-I", str(SOURCE), "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert helped.returncode == 0, helped.stderr
    assert "--port" in helped.stdout


# --- review fixes: hostile bodies and headers -----------------------------------------------------


def raw_exchange(path: Path, request: bytes) -> bytes:
    """Send `request` whole, half-close, and read the full reply."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as raw:
        raw.connect(str(path))
        raw.sendall(request)
        raw.shutdown(socket.SHUT_WR)
        chunks: list[bytes] = []
        while chunk := raw.recv(65536):
            chunks.append(chunk)
    return b"".join(chunks)


def test_deeply_nested_json_is_422_not_a_crash() -> None:
    status, _ = respond("POST", "/v1/check", b"[" * 100_000, constant())
    assert status == 422


def test_oversized_body_is_drained_so_the_413_is_read(server: Path) -> None:
    size = MAX_BODY_BYTES + 1
    head = f"POST /v1/check HTTP/1.1\r\nHost: checker\r\nContent-Length: {size}\r\n\r\n"
    reply = raw_exchange(server, head.encode("ascii") + b"x" * size)
    assert reply.startswith(b"HTTP/1.0 413")
    assert b"body too large" in reply


@pytest.mark.parametrize("value", ["²", "-1", "1e3", " "])
def test_non_ascii_decimal_content_length_is_422(server: Path, value: str) -> None:
    head = f"POST /v1/check HTTP/1.1\r\nHost: checker\r\nContent-Length: {value}\r\n\r\n"
    reply = raw_exchange(server, head.encode("latin-1"))
    assert reply.startswith(b"HTTP/1.0 422")


@pytest.mark.parametrize("method", ["HEAD", "PATCH", "OPTIONS"])
def test_other_http_methods_are_404_like_the_fake(server: Path, method: str) -> None:
    reply = raw_exchange(server, f"{method} /v1/check HTTP/1.0\r\nHost: checker\r\n\r\n".encode())
    assert reply.startswith(b"HTTP/1.0 404")
    if method == "HEAD":
        assert reply.endswith(b"\r\n\r\n")  # headers only
