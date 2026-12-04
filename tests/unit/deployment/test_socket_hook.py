"""guard/socket_hook.py (DOC3-private_deployment §P.3.2, §P.11; L3). The policy is driven
directly in this process; the hook itself is installed only in Python subprocesses, because an
audit hook cannot be removed. Nothing here resolves a public name or sends a packet: blocked
events raise before the operation, and observe-mode connects are raised with `sys.audit`."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

from amber.deployment import EgressViolation, call_context
from amber.deployment.egress_types import Committed, Durability, EgressLogRow
from amber.deployment.guard.socket_hook import SocketMode, SocketPolicy, socket_policy
from tests.unit.deployment.dp_helpers import REPO_ROOT
from tests.unit.deployment.egress_fakes import FakeClock, FakeLog, profile


def _policy(
    mode: SocketMode, log: FakeLog | None = None, subnet: str | None = None
) -> SocketPolicy:
    return socket_policy(
        profile("private"), mode, log=log or FakeLog(), clock=FakeClock(), core_subnet=subnet
    )


class _Sock:
    def __init__(self, family: int = socket.AF_INET) -> None:
        self.family = family


def _ctx() -> Any:
    return call_context(
        run_id="RUN-1",
        request_id="REQ-1",
        correlation_id="COR-1",
        project_id="P1",
        scope_id="S1",
        caller="bid_leveling",
        channel="core.llm",
        call_kind="model",
        purpose="llm.chat",
        field_paths=(),
    )


def test_strict_lookups() -> None:
    log = FakeLog()
    policy = _policy("strict", log)
    for host in ("localhost", "llm", "CHECKER", "parser", "127.0.0.1", b"llm", None):
        policy.hook("socket.getaddrinfo", (host, 80, 0, 0, 0))
    policy.hook("socket.gethostbyname", ("llm",))
    assert log.rows == []
    with pytest.raises(EgressViolation) as info:
        policy.hook("socket.getaddrinfo", ("api.example.com", 443, 0, 0, 0))
    assert info.value.rule_id == "PD-6"
    with pytest.raises(EgressViolation):
        policy.hook("socket.gethostbyname", ("api.example.com",))
    rows = [r for r, _ in log.rows]
    assert [(r.destination, r.decision, r.caller) for r in rows] == [
        ("api.example.com:443", "block", "deployment"),
        ("api.example.com:0", "block", "deployment"),
    ]
    assert all(r.call_kind == "socket" and r.channel == "socket_hook" for r in rows)
    assert all(d == "every_row" for _, d in log.rows)


def test_strict_connect() -> None:
    log = FakeLog()
    policy = _policy("strict", log, subnet="10.20.0.0/16")
    policy.hook("socket.connect", (_Sock(), ("127.0.0.1", 8080)))
    policy.hook("socket.connect", (_Sock(socket.AF_INET6), ("::1", 8080, 0, 0)))
    policy.hook("socket.connect", (_Sock(), ("10.20.3.4", 8080)))
    policy.hook("socket.connect", (_Sock(), ("llm", 8080)))
    policy.hook("socket.connect", (_Sock(socket.AF_UNIX), "/tmp/x.sock"))
    assert log.rows == []
    with _ctx(), pytest.raises(EgressViolation):
        policy.hook("socket.connect", (_Sock(), ("192.0.2.1", 443)))
    with pytest.raises(EgressViolation):
        _policy("strict", log).hook("socket.connect", (_Sock(), ("10.20.3.4", 8080)))
    first, _ = log.rows[0]
    assert (first.destination, first.caller, first.run_id) == (
        "192.0.2.1:443",
        "bid_leveling",
        "RUN-1",
    )


def test_observe_never_raises_and_logs_unguarded_connects() -> None:
    log = FakeLog()
    policy = _policy("observe", log)
    policy.hook("socket.getaddrinfo", ("api.example.com", 443, 0, 0, 0))
    policy.hook("socket.connect", (_Sock(), ("127.0.0.1", 80)))
    with _ctx():
        policy.hook("socket.connect", (_Sock(), ("192.0.2.1", 443)))
    assert log.rows == []
    policy.hook("socket.connect", (_Sock(), ("192.0.2.1", 443)))
    [(row, _)] = log.rows
    assert (row.decision, row.rule_id, row.reason_code.value) == (
        "allow",
        "PD-6",
        "UNGUARDED_SOCKET",
    )
    log.broken = True
    policy.hook("socket.connect", (_Sock(), ("192.0.2.1", 443)))  # still no exception


def test_strict_datagrams_and_reverse_lookups() -> None:
    log = FakeLog()
    policy = _policy("strict", log)
    policy.hook("socket.sendto", (_Sock(), ("127.0.0.1", 53)))
    policy.hook("socket.sendmsg", (_Sock(), None))
    policy.hook("socket.gethostbyaddr", ("127.0.0.1",))
    policy.hook("socket.gethostbyaddr", ("llm",))
    assert log.rows == []
    with pytest.raises(EgressViolation):
        policy.hook("socket.sendto", (_Sock(), ("192.0.2.1", 53)))
    with pytest.raises(EgressViolation):
        policy.hook("socket.sendmsg", (_Sock(), ("192.0.2.1", 53)))
    with pytest.raises(EgressViolation):
        policy.hook("socket.gethostbyaddr", ("192.0.2.9",))
    assert [r.destination for r, _ in log.rows] == ["192.0.2.1:53", "192.0.2.1:53", "192.0.2.9:0"]
    observe = FakeLog()
    _policy("observe", observe).hook("socket.sendto", (_Sock(), ("192.0.2.1", 53)))
    _policy("observe", observe).hook("socket.sendmsg", (_Sock(), ("192.0.2.1", 53)))
    assert observe.rows == []  # observe logs connects only: no fsynced row per datagram


def test_strict_getnameinfo_is_a_reverse_lookup() -> None:
    log = FakeLog()
    policy = _policy("strict", log)
    policy.hook("socket.getnameinfo", (("127.0.0.1", 80), 0))
    assert log.rows == []
    with pytest.raises(EgressViolation):
        policy.hook("socket.getnameinfo", (("192.0.2.9", 443), 0))
    assert [r.destination for r, _ in log.rows] == ["192.0.2.9:0"]
    _policy("observe", log).hook("socket.getnameinfo", (("192.0.2.9", 443), 0))
    assert len(log.rows) == 1


def test_unrelated_events_and_reentrant_hook_pass() -> None:
    class ReentrantLog(FakeLog):
        def __init__(self) -> None:
            super().__init__()
            self.policy: SocketPolicy | None = None

        def append(self, row: EgressLogRow, *, durable: Durability) -> Committed:
            assert self.policy is not None
            # the writer's own I/O firing a socket event on the same thread
            self.policy.hook("socket.getaddrinfo", ("api.example.com", 443, 0, 0, 0))
            return super().append(row, durable=durable)

    log = ReentrantLog()
    policy = _policy("strict", log)
    log.policy = policy
    policy.hook("open", ("/etc/hosts", "r", 0))
    with pytest.raises(EgressViolation):
        policy.hook("socket.connect", (_Sock(), ("192.0.2.1", 443)))
    assert len(log.rows) == 1


SCRIPT = textwrap.dedent(
    """
    import asyncio, json, socket, sys
    from pathlib import Path
    from amber.deployment import EgressViolation, install_socket_guard
    from amber.deployment.config import LogPolicy
    from amber.deployment.egress_log import ChainWriter
    from tests.unit.deployment.egress_fakes import FakeClock, profile

    mode, path = sys.argv[1], Path(sys.argv[2])
    log = ChainWriter(
        jsonl_path=path,
        policy=LogPolicy(local_fsync_interval_ms=0),
        clock=FakeClock(),
        repo=None,
        mirror_only=True,
    )
    install_socket_guard(profile("private"), mode, log=log, core_subnet="10.20.0.0/16")
    out = {}

    def attempt(name, fn):
        try:
            fn()
            out[name] = "ok"
        except EgressViolation as exc:
            out[name] = "violation:" + exc.destination

    sock = socket.socket()
    sock.settimeout(1)
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    attempt("dns_local", lambda: socket.getaddrinfo("localhost", 80))
    attempt("dns_public", lambda: socket.getaddrinfo("api.example.com", 443))
    attempt("reverse_public", lambda: socket.gethostbyaddr("192.0.2.7"))
    # real calls: the hook raises before the syscall, so nothing leaves the machine
    attempt("connect_public", lambda: sock.connect(("192.0.2.1", 443)))
    attempt("sendto_public", lambda: udp.sendto(b"x", ("192.0.2.2", 53)))
    attempt("connect_subnet", lambda: sys.audit("socket.connect", sock, ("10.20.0.9", 80)))

    async def through_httpx():
        from amber.core.llm.egress_stub import egress_refusal
        import httpx
        async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport()) as client:
            try:
                await client.get("http://192.0.2.3:9/")
                out["httpcore_connect"] = "ok"
            except Exception as exc:
                found = egress_refusal(exc)
                out["httpcore_connect"] = type(exc).__name__ + ":" + type(found).__name__

    asyncio.run(through_httpx())

    async def lookups():
        loop = asyncio.get_running_loop()
        await loop.getaddrinfo("localhost", 80)
        out["executor_local"] = "ok"
        try:
            await loop.getaddrinfo("api.example.com", 443)
            out["executor_public"] = "ok"
        except EgressViolation as exc:
            out["executor_public"] = "violation:" + exc.destination

    asyncio.run(lookups())
    try:
        install_socket_guard(profile("private"), mode, log=log)
        out["second_install"] = "ok"
    except RuntimeError:
        out["second_install"] = "refused"
    sock.close()
    udp.close()
    log.close()
    print(json.dumps(out))
    """
)


def _run(mode: str, tmp_path: Path) -> tuple[dict[str, str], list[dict[str, Any]]]:
    mirror = tmp_path / "egress.jsonl"
    done = subprocess.run(
        [sys.executable, "-c", SCRIPT, mode, str(mirror)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    rows = [json.loads(line) for line in mirror.read_text().splitlines()] if mirror.exists() else []
    return json.loads(done.stdout.strip().splitlines()[-1]), rows


def test_socket_hook_strict(tmp_path: Path) -> None:
    out, rows = _run("strict", tmp_path)
    assert out == {
        "dns_local": "ok",
        "dns_public": "violation:api.example.com:443",
        "reverse_public": "violation:192.0.2.7:0",
        "connect_public": "violation:192.0.2.1:443",
        "sendto_public": "violation:192.0.2.2:53",
        "connect_subnet": "ok",
        "httpcore_connect": "ConnectError:EgressViolation",
        "executor_local": "ok",
        "executor_public": "violation:api.example.com:443",
        "second_install": "refused",
    }
    assert [(r["destination"], r["decision"], r["caller"]) for r in rows] == [
        ("api.example.com:443", "block", "deployment"),
        ("192.0.2.7:0", "block", "deployment"),
        ("192.0.2.1:443", "block", "deployment"),
        ("192.0.2.2:53", "block", "deployment"),
        ("192.0.2.3:9", "block", "deployment"),
        ("api.example.com:443", "block", "deployment"),
    ]
    assert {(r["rule_id"], r["reason_code"], r["call_kind"]) for r in rows} == {
        ("PD-6", "UNGUARDED_SOCKET", "socket")
    }


def test_socket_hook_observe_never_raises(tmp_path: Path) -> None:
    # observe never blocks, so a real public lookup or connect would leave the machine: the
    # script raises the audit events with sys.audit instead.
    script_out, rows = _run_observe(tmp_path)
    assert script_out == {"connect_public": "ok", "dns_public": "ok", "second_install": "refused"}
    assert [(r["destination"], r["decision"]) for r in rows] == [("192.0.2.1:443", "allow")]


OBSERVE_SCRIPT = textwrap.dedent(
    """
    import json, socket, sys
    from pathlib import Path
    from amber.deployment import install_socket_guard
    from amber.deployment.config import LogPolicy
    from amber.deployment.egress_log import ChainWriter
    from tests.unit.deployment.egress_fakes import FakeClock, profile

    path = Path(sys.argv[1])
    log = ChainWriter(
        jsonl_path=path,
        policy=LogPolicy(local_fsync_interval_ms=0),
        clock=FakeClock(),
        repo=None,
        mirror_only=True,
    )
    install_socket_guard(profile("hybrid"), "observe", log=log)
    sock = socket.socket()
    out = {}
    sys.audit("socket.connect", sock, ("192.0.2.1", 443))
    out["connect_public"] = "ok"
    sys.audit("socket.getaddrinfo", "api.example.com", 443, 0, 0, 0)
    out["dns_public"] = "ok"
    try:
        install_socket_guard(profile("hybrid"), "strict", log=log)
        out["second_install"] = "ok"
    except RuntimeError:
        out["second_install"] = "refused"
    sock.close()
    log.close()
    print(json.dumps(out))
    """
)


def _run_observe(tmp_path: Path) -> tuple[dict[str, str], list[dict[str, Any]]]:
    mirror = tmp_path / "egress.jsonl"
    done = subprocess.run(
        [sys.executable, "-c", OBSERVE_SCRIPT, str(mirror)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    rows = [json.loads(line) for line in mirror.read_text().splitlines()]
    return json.loads(done.stdout.strip().splitlines()[-1]), rows
