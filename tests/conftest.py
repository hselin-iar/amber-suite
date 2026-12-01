"""Suite-wide test guard: no test reaches the network (DOC3-overall §3.9, `no_raw_http_clients`).

`socket.connect` is monkeypatched for every test. Local Unix-domain sockets stay allowed, and so
does the loopback connect inside `socket.socketpair()` (Windows builds the pair from an AF_INET
loopback connection, and asyncio's event loop calls it on every start). A test
that genuinely needs the network does not exist in this suite: outside traffic goes through
`core/fetch` and `core/llm`, and tests use the fakes in `tests/fakes/`.
"""

from __future__ import annotations

import socket
import threading
from collections.abc import Callable
from typing import Any

import pytest


class NetworkBlockedError(RuntimeError):
    """Raised when code under test tries to open a network connection."""


_IN_SOCKETPAIR = threading.local()


def _is_unix(sock: socket.socket) -> bool:
    return getattr(socket, "AF_UNIX", None) is not None and sock.family == socket.AF_UNIX


def _allowed(sock: socket.socket) -> bool:
    return _is_unix(sock) or getattr(_IN_SOCKETPAIR, "active", False)


def allow_socketpair_connect[**P, R](make_pair: Callable[P, R]) -> Callable[P, R]:
    """Wrap a socketpair factory so the connect it makes internally is not blocked."""

    def guarded(*args: P.args, **kwargs: P.kwargs) -> R:
        _IN_SOCKETPAIR.active = True
        try:
            return make_pair(*args, **kwargs)
        finally:
            _IN_SOCKETPAIR.active = False

    return guarded


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def guarded_connect(self: socket.socket, address: Any) -> None:
        if _allowed(self):
            return real_connect(self, address)
        raise NetworkBlockedError(f"network access blocked in tests: connect to {address!r}")

    def guarded_connect_ex(self: socket.socket, address: Any) -> int:
        if _allowed(self):
            return real_connect_ex(self, address)
        raise NetworkBlockedError(f"network access blocked in tests: connect_ex to {address!r}")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket, "socketpair", allow_socketpair_connect(socket.socketpair))
