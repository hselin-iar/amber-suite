"""Suite-wide test guard: no test reaches the network (DOC3-overall §3.9, `no_raw_http_clients`).

`socket.connect` is monkeypatched for every test. Local Unix-domain sockets stay allowed. A test
that genuinely needs the network does not exist in this suite: outside traffic goes through
`core/fetch` and `core/llm`, and tests use the fakes in `tests/fakes/`.
"""

from __future__ import annotations

import socket
from typing import Any

import pytest


class NetworkBlockedError(RuntimeError):
    """Raised when code under test tries to open a network connection."""


def _is_unix(sock: socket.socket) -> bool:
    return getattr(socket, "AF_UNIX", None) is not None and sock.family == socket.AF_UNIX


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def guarded_connect(self: socket.socket, address: Any) -> None:
        if _is_unix(self):
            return real_connect(self, address)
        raise NetworkBlockedError(f"network access blocked in tests: connect to {address!r}")

    def guarded_connect_ex(self: socket.socket, address: Any) -> int:
        if _is_unix(self):
            return real_connect_ex(self, address)
        raise NetworkBlockedError(f"network access blocked in tests: connect_ex to {address!r}")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
