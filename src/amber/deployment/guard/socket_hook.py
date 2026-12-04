"""Socket audit hook (§P.3.2, L3; §P.14): `socket.connect`, `socket.sendto`/`socket.sendmsg` (with
an address; strict only), `socket.getaddrinfo`, `socket.gethostbyname`, `socket.gethostbyaddr`,
`socket.getnameinfo`. Strict (private) raises `EgressViolation` after writing a `call_kind=socket`
PD-6/UNGUARDED_SOCKET row; observe (cloud, hybrid) never raises and writes an allow row for a
connect outside any `call_context`. An audit hook cannot be removed: the policy is immutable, the
allow path allocation-light, and a hook firing while the log writer's lock is held on the same
thread must not deadlock.

Strict: name lookups pass for `localhost`, the compose service names of the local registry and IP
literals (the connect check decides those); a reverse lookup (`gethostbyaddr`, `getnameinfo`) only
for a local address; `connect`/`sendto`/`sendmsg` pass for AF_UNIX, no address, loopback, an address
inside `core_subnet`, or a local service name. Observe logs connects only (no fsynced row per
datagram): a loopback or Unix-socket connect is not egress and writes nothing; lookups write
nothing. A lookup run by asyncio in its executor thread has no call context, so its row carries
caller "deployment". Rows are written with `LogSink.append` (the JSONL commit path, synchronous,
thread-safe; the writer chains a nested append made while it holds its lock). A hook firing inside
the hook on the same thread passes.
"""

from __future__ import annotations

import contextlib
import hashlib
import ipaddress
import socket
import sys
import threading
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal, cast

from amber.core.contract.tasks.deployment import CallerId, DecisionReason, DestinationClass
from amber.core.ports import Clock
from amber.deployment.egress import local_services
from amber.deployment.egress_types import (
    AuditUnavailable,
    EgressLogRow,
    EgressViolation,
    LogSink,
)
from amber.deployment.guard.context import current_context
from amber.deployment.models import LoadedProfile

SocketMode = Literal["strict", "observe"]

_DATAGRAM = frozenset({"socket.sendto", "socket.sendmsg"})
"""Strict only; the address may be None (a connected socket)."""
_EVENTS = _DATAGRAM | {
    "socket.connect",
    "socket.getaddrinfo",
    "socket.gethostbyname",
    "socket.gethostbyaddr",
    "socket.getnameinfo",
}
_EMPTY_HASH = "sha256:" + hashlib.sha256(b"").hexdigest()
_GUARD_CALLER: CallerId = "deployment"
_installed = False
_installed_mode: SocketMode | None = None
_install_lock = threading.Lock()


class _WallClock:
    """`install_socket_guard` takes no clock: hook rows are stamped with the UTC wall clock."""

    def now(self) -> datetime:
        return datetime.now(UTC)

    def today(self) -> date:
        return self.now().date()


@dataclass(frozen=True, slots=True)
class SocketPolicy:
    """The immutable policy behind the hook; `hook(event, args)` is what the interpreter
    calls. Tests drive it directly, without installing it."""

    mode: SocketMode
    log: LogSink
    profile_hash: str
    names: frozenset[str]
    """`localhost` plus the compose service names (lower case)."""
    subnet: ipaddress.IPv4Network | ipaddress.IPv6Network | None
    clock: Clock
    busy: threading.local

    def hook(self, event: str, args: tuple[Any, ...]) -> None:
        if event not in _EVENTS:
            return
        if getattr(self.busy, "active", False):
            return
        self.busy.active = True
        try:
            if event == "socket.connect":
                self._connect(args[0], args[1])
            elif event in _DATAGRAM:
                if self.mode == "strict":
                    self._connect(args[0], args[1])
            elif event == "socket.getaddrinfo":
                self._lookup(args[0], args[1])
            elif event == "socket.gethostbyaddr":
                self._reverse(args[0])
            elif event == "socket.getnameinfo":
                self._reverse(_host_of(args[0]))
            else:
                self._lookup(args[0], 0)
        finally:
            self.busy.active = False

    # --- events --------------------------------------------------------------------------------

    def _lookup(self, host: Any, port: Any) -> None:
        if self.mode == "observe" or self._name_allowed(host):
            return
        self._violation(_text(host), port)

    def _reverse(self, host: Any) -> None:
        """A reverse lookup asks a resolver about the address: allowed only for local ones."""
        if self.mode == "observe" or self._local_address(host):
            return
        self._violation(_text(host), 0)

    def _connect(self, sock: Any, address: Any) -> None:
        if getattr(sock, "family", None) == socket.AF_UNIX or not isinstance(address, tuple):
            return
        parts = cast("tuple[Any, ...]", address)
        host: Any = parts[0] if parts else None
        port: Any = parts[1] if len(parts) > 1 else 0
        if self._local_address(host):
            return
        if self.mode == "strict":
            self._violation(_text(host), port)
        if current_context() is None:
            self._write(_text(host), port, decision="allow")

    # --- checks --------------------------------------------------------------------------------

    def _name_allowed(self, host: Any) -> bool:
        if host is None:
            return True
        name = _text(host).lower()
        if name in self.names:
            return True
        try:
            ipaddress.ip_address(name)
        except ValueError:
            return False
        return True

    def _local_address(self, host: Any) -> bool:
        name = _text(host).lower()
        try:
            ip = ipaddress.ip_address(name.partition("%")[0])
        except ValueError:
            return self.mode == "strict" and name in self.names
        if ip.is_loopback:
            return True
        return self.subnet is not None and ip in self.subnet

    # --- effects -------------------------------------------------------------------------------

    def _violation(self, host: str, port: Any) -> None:
        self._write(host, port, decision="block")
        raise EgressViolation(f"{host}:{_port(port)}")

    def _write(self, host: str, port: Any, *, decision: Literal["allow", "block"]) -> None:
        ctx = current_context()
        destination_class: DestinationClass = "external"
        row = EgressLogRow(
            ts=self.clock.now(),
            caller=ctx.caller if ctx is not None else _GUARD_CALLER,
            channel="socket_hook",
            call_kind="socket",
            destination=f"{host}:{_port(port)}",
            destination_class=destination_class,
            data_class="unclassified",
            decision=decision,
            rule_id="PD-6",
            reason_code=DecisionReason.UNGUARDED_SOCKET,
            payload_hash=_EMPTY_HASH,
            payload_bytes=0,
            profile_hash=self.profile_hash,
            run_id=ctx.run_id if ctx is not None else None,
            request_id=ctx.request_id if ctx is not None else None,
            correlation_id=ctx.correlation_id if ctx is not None else None,
        )
        # A broken chain never turns into a different exception here: strict raises
        # EgressViolation anyway and observe never raises; every later `check()` is PD-5.
        with contextlib.suppress(AuditUnavailable):
            self.log.append(row, durable="every_row")


def _host_of(address: Any) -> Any:
    """The host of a `getnameinfo` sockaddr tuple."""
    if isinstance(address, tuple):
        parts = cast("tuple[Any, ...]", address)
        return parts[0] if parts else None
    return address


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("ascii", errors="replace")
    return str(value)


def _port(value: Any) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError):
        return 0
    return port if 0 <= port <= 65535 else 0


def socket_policy(
    profile: LoadedProfile,
    mode: SocketMode,
    *,
    log: LogSink,
    clock: Clock,
    core_subnet: str | None = None,
) -> SocketPolicy:
    return SocketPolicy(
        mode=mode,
        log=log,
        profile_hash=profile.hash,
        names=frozenset({"localhost", *(n.lower() for n in local_services(profile).names)}),
        subnet=ipaddress.ip_network(core_subnet) if core_subnet is not None else None,
        clock=clock,
        busy=threading.local(),
    )


def install_socket_guard(
    profile: LoadedProfile,
    mode: SocketMode,
    *,
    log: LogSink,
    core_subnet: str | None = None,
) -> None:
    """`sys.addaudithook(...)`. `core_subnet` is a CIDR (env-fed later, L5); None allows only
    loopback and Unix sockets for `connect`. Once per process: a second call raises
    RuntimeError (an audit hook cannot be removed or replaced)."""
    global _installed, _installed_mode
    policy = socket_policy(profile, mode, log=log, clock=_WallClock(), core_subnet=core_subnet)
    with _install_lock:
        if _installed:
            raise RuntimeError("socket guard already installed")
        sys.addaudithook(policy.hook)
        _installed = True
        _installed_mode = mode


def installed_mode() -> SocketMode | None:
    """The mode of the installed socket guard; None when none is installed (read-only; RT-03)."""
    return _installed_mode
