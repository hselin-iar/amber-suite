"""Gate `no_raw_http_clients` (DOC3-overall §3.9 egress invariant).

No module opens a network socket except through `core/fetch`, `core/llm` or the egress guard's
`deployment/guard` (DOC3-private_deployment §P.3.2). Two checks:
1. Runtime: `tests/conftest.py` monkeypatches `socket.connect` for every test; importing every
   `amber` module under that patch must not try to connect.
2. Static: outside `core/fetch`, `core/llm` and `deployment/guard` no module imports an HTTP
   client or raw socket library; outside `core/llm` no module imports an LLM SDK.
"""

from __future__ import annotations

import asyncio
import importlib
import pkgutil
import socket
from pathlib import Path

import pytest

import amber
from tests.conftest import NetworkBlockedError, allow_socketpair_connect
from tests.gates._scan import AMBER_ROOT, find_imports, iter_python_files, rel

HTTP_CLIENTS = (
    "httpx",
    "requests",
    "urllib.request",
    "urllib3",
    "aiohttp",
    "http.client",
    "socket",
    "websocket",
    "websockets",
    "pycurl",
)
LLM_SDKS = (
    "anthropic",
    "openai",
    "google.genai",
    "google.generativeai",
    "mistralai",
    "cohere",
    "ollama",
    "litellm",
)
HTTP_ALLOWED = (
    AMBER_ROOT / "core" / "fetch",
    AMBER_ROOT / "core" / "llm",
    AMBER_ROOT / "deployment" / "guard",
)
LLM_ALLOWED = (AMBER_ROOT / "core" / "llm",)


def _inside(path: Path, roots: tuple[Path, ...]) -> bool:
    return any(path.is_relative_to(root) for root in roots)


def raw_client_hits(source: str, path: Path) -> list[str]:
    hits: list[str] = []
    for banned, allowed in ((HTTP_CLIENTS, HTTP_ALLOWED), (LLM_SDKS, LLM_ALLOWED)):
        if _inside(path, allowed):
            continue
        hits.extend(
            f"{rel(h.path)}:{h.line} imports {h.module}" for h in find_imports(source, path, banned)
        )
    return hits


def test_socket_connect_is_blocked_in_tests() -> None:
    with (
        pytest.raises(NetworkBlockedError),
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
    ):
        sock.connect(("127.0.0.1", 9))


def test_importing_every_amber_module_opens_no_socket() -> None:
    names = [m.name for m in pkgutil.walk_packages(amber.__path__, prefix="amber.")]
    for name in names:
        importlib.import_module(name)
    assert "amber.core" in names


def test_no_raw_http_or_llm_client_outside_fetch_and_llm() -> None:
    hits = [h for p in iter_python_files(AMBER_ROOT) for h in raw_client_hits(p.read_text(), p)]
    assert not hits, "raw HTTP/LLM client outside core/fetch, core/llm (AP-06):\n" + "\n".join(hits)


PLANTED = "import httpx\nfrom openai import OpenAI\n"


def test_gate_flags_a_planted_client_in_a_specialist() -> None:
    path = AMBER_ROOT / "specialists" / "compliance" / "probe.py"
    assert len(raw_client_hits(PLANTED, path)) == 3


def test_gate_allows_http_in_fetch_and_llm_but_llm_sdk_only_in_llm() -> None:
    fetch = AMBER_ROOT / "core" / "fetch" / "probe.py"
    llm = AMBER_ROOT / "core" / "llm" / "probe.py"
    assert [h.split(" imports ")[1] for h in raw_client_hits(PLANTED, fetch)] == [
        "openai",
        "openai.OpenAI",
    ]
    assert raw_client_hits(PLANTED, llm) == []


def _windows_like_socketpair() -> tuple[socket.socket, socket.socket]:
    """What socket.socketpair() does on Windows: an AF_INET loopback listen plus connect."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        client.connect(listener.getsockname())
        server, _ = listener.accept()
    return server, client


def test_socketpair_loopback_connect_is_allowed_only_inside_socketpair() -> None:
    server, client = allow_socketpair_connect(_windows_like_socketpair)()
    server.close()
    client.close()
    with pytest.raises(NetworkBlockedError):
        _windows_like_socketpair()


def test_asyncio_event_loop_starts_under_the_guard() -> None:
    assert asyncio.run(asyncio.sleep(0, result="ok")) == "ok"
    first, second = socket.socketpair()
    first.close()
    second.close()
