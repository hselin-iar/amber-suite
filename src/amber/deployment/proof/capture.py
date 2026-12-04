"""Raw host capture parsers -> `CaptureSummary` without third-party pcap libraries (§P.3.12).

Supports Linux `tcpdump`, Linux iptables/nftables drop counters + `PD_EDGE_DROP` journal lines,
Windows `pktmon etl2txt`, and Windows Firewall `pfirewall.log` using stdlib `ipaddress` and `re`.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from amber.core.contract.tasks.deployment import CaptureSummary

__all__ = [
    "DEFAULT_TCPDUMP_FILTER",
    "LOCAL_DST_NETWORKS",
    "EdgeCounterSummary",
    "edge_counter_delta",
    "parse_tcpdump_lines",
    "sha256_file",
    "summarise_pktmon_text",
    "summarise_tcpdump",
    "summarise_wf_log",
]

DEFAULT_TCPDUMP_FILTER: Final = (
    "not (dst net 10.0.0.0/8 or dst net 172.16.0.0/12 or dst net 192.168.0.0/16 "
    "or dst net 127.0.0.0/8 or ip6 dst net ::1/128 or ip6 dst net fe80::/10)"
)
LOCAL_DST_NETWORKS: Final = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
        "::1/128",
        "fe80::/10",
    )
)

# TCPDump-style IP / IP6 endpoint line emitted by `tcpdump -nn -q` and `pktmon etl2txt`:
# e.g. `12:00:01.100000 IP 172.28.0.10.50000 > 172.28.0.11.8080: tcp 0` or
# `12:00:01.100000 IP6 fd00::10.50000 > 2606:4700::1111.443: tcp 0`. The destination runs to the
# `:` that ends the endpoint pair, so the colons inside an IPv6 address stay in it.
_PACKET_LINE = re.compile(r"\b(?:IP6|IP)\s+(\S+)\s+>\s+(\S+?):?(?:\s|$)")
# A packet line starts with its timestamp; other lines (tool banners) carry no packet.
_PACKET_TIMESTAMP = re.compile(r"^\s*(?:\d{4}-\d{2}-\d{2}[ T])?\d{2}:\d{2}:\d{2}(?:\.\d+)?\s")


@dataclass(frozen=True)
class EdgeCounterSummary:
    """Delta between before/after `edge_rule.sh status` snapshots plus journal drop lines."""

    before_drop: int
    after_drop: int
    edge_drop_counter: int
    pd_edge_drop_lines: int


def sha256_bytes(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return f"sha256:{h.hexdigest()}"


def _compose_networks(
    compose_cidrs: Sequence[str],
) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """With no compose CIDR every packet would count as host background, so none is refused."""
    if not compose_cidrs:
        raise ValueError("at least one compose CIDR is required")
    return [ipaddress.ip_network(c, strict=False) for c in compose_cidrs]


def _packet_endpoints(
    line: str, tool: str
) -> tuple[
    ipaddress.IPv4Address | ipaddress.IPv6Address, ipaddress.IPv4Address | ipaddress.IPv6Address
]:
    m = _PACKET_LINE.search(line)
    if m is None:
        raise ValueError(f"{tool}: unrecognised packet line {line.strip()[:120]!r}")
    src_ip = _strip_endpoint_ip(m.group(1))
    dst_ip = _strip_endpoint_ip(m.group(2))
    if src_ip is None or dst_ip is None:
        raise ValueError(f"{tool}: unparseable endpoint in {line.strip()[:120]!r}")
    return src_ip, dst_ip


def parse_tcpdump_lines(text: str) -> int:
    """Count packet lines returned by `tcpdump -nn -q -r` (ignores blank / status lines); a line
    that is not an IP/IP6 packet with parseable endpoints raises `ValueError`."""
    count = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("reading from file"):
            continue
        _packet_endpoints(line, "tcpdump")
        count += 1
    return count


def _run_tcpdump_cmd(pcap: Path, bpf_filter: str | None) -> str:
    cmd = ["tcpdump", "-nn", "-q", "-r", str(pcap)]
    if bpf_filter:
        cmd.append(bpf_filter)
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        detail = proc.stderr.strip() or f"exit {proc.returncode}"
        raise RuntimeError(f"tcpdump read failed: {detail}")
    return proc.stdout


def summarise_tcpdump(
    pcap: Path,
    compose_cidrs: Sequence[str],
    *,
    capture_id: str,
    window_start: datetime,
    window_end: datetime,
    interfaces: Sequence[str] = ("any",),
    filter_expr: str = DEFAULT_TCPDUMP_FILTER,
    edge_drop_counter: int | None = None,
    run_tcpdump: Callable[[Path, str | None], str] | None = None,
) -> CaptureSummary:
    """Parse a pcap via `tcpdump -nn -q -r` twice (§P.3.12): compose source clause vs total.

    The runner raises when tcpdump exits non-zero (an empty, truncated or non-pcap file), so empty
    output means tcpdump read a valid capture with no matching packet."""
    runner = run_tcpdump or _run_tcpdump_cmd
    validated_cidrs = [str(n) for n in _compose_networks(compose_cidrs)]
    total_packets = parse_tcpdump_lines(runner(pcap, None))
    src_clause = "(" + " or ".join(f"src net {cidr}" for cidr in validated_cidrs) + ")"
    compose_packets = parse_tcpdump_lines(runner(pcap, src_clause))
    if compose_packets > total_packets:
        raise ValueError(
            f"tcpdump: {compose_packets} compose packets exceed {total_packets} packets in total"
        )
    host_bg = total_packets - compose_packets
    return CaptureSummary(
        capture_id=capture_id,
        host_os="Linux",
        tool="tcpdump",
        window_start=window_start,
        window_end=window_end,
        interfaces=list(interfaces),
        filter=filter_expr,
        compose_cidrs=validated_cidrs,
        non_local_packets=compose_packets,
        host_background_packets=host_bg,
        edge_drop_counter=edge_drop_counter,
        file_sha256=sha256_file(pcap),
    )


def edge_counter_delta(
    before_json: Mapping[str, Any],
    after_json: Mapping[str, Any],
    *,
    journalctl_text: str = "",
) -> EdgeCounterSummary:
    """Compute iptables/nftables DROP delta across run window; count `PD_EDGE_DROP` lines."""
    before_raw = before_json.get("drop_packets")
    after_raw = after_json.get("drop_packets")
    if not isinstance(before_raw, int) or isinstance(before_raw, bool):
        raise ValueError("before edge status missing integer drop_packets")
    if not isinstance(after_raw, int) or isinstance(after_raw, bool):
        raise ValueError("after edge status missing integer drop_packets")
    if after_raw < before_raw:
        raise ValueError(f"edge drop counter rolled backwards ({before_raw} -> {after_raw})")
    pd_lines = sum(1 for line in journalctl_text.splitlines() if "PD_EDGE_DROP" in line)
    return EdgeCounterSummary(
        before_drop=before_raw,
        after_drop=after_raw,
        edge_drop_counter=after_raw - before_raw,
        pd_edge_drop_lines=pd_lines,
    )


def _strip_endpoint_ip(token: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    candidate = token.strip().rstrip(":,")
    if not candidate:
        return None
    if candidate.startswith("["):
        end = candidate.find("]")
        if end > 1:
            candidate = candidate[1:end]
    # Exact IP without port first (handles bare IPv6/IPv4 addresses cleanly).
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        pass
    # `tcpdump` / `pktmon etl2txt` attaches `.port` (or `:port` on some builds).
    for sep in (".", ":"):
        head, _, tail = candidate.rpartition(sep)
        if head and tail.isdigit():
            try:
                return ipaddress.ip_address(head)
            except ValueError:
                continue
    return None


def _is_local_dst(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(ip in net for net in LOCAL_DST_NETWORKS)


def _in_networks(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    nets: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    return any(ip in net for net in nets)


def _read_text_and_hash(source: Path | str) -> tuple[str, str]:
    if isinstance(source, Path):
        return source.read_text(encoding="utf-8", errors="replace"), sha256_file(source)
    return source, sha256_bytes(source.encode("utf-8"))


def summarise_pktmon_text(
    txt: Path | str,
    compose_cidrs: Sequence[str],
    *,
    capture_id: str,
    window_start: datetime,
    window_end: datetime,
    interfaces: Sequence[str] = ("nics",),
    filter_expr: str = "pktmon tcp syn; pktmon udp 53",
    edge_drop_counter: int | None = None,
) -> CaptureSummary:
    """Parse `pktmon etl2txt` tcpdump-style text into a `CaptureSummary` (§P.3.12).

    Every timestamped line must be an IP/IP6 packet with parseable endpoints; a capture with no
    packet line at all raises, because the text has no header that proves an empty capture."""
    content, digest = _read_text_and_hash(txt)
    compose_nets = _compose_networks(compose_cidrs)
    packets = 0
    non_local = 0
    host_bg = 0
    for line in content.splitlines():
        if not _PACKET_TIMESTAMP.match(line):
            continue
        src_ip, dst_ip = _packet_endpoints(line, "pktmon")
        packets += 1
        if _is_local_dst(dst_ip):
            continue
        if _in_networks(src_ip, compose_nets):
            non_local += 1
        else:
            host_bg += 1
    if packets == 0:
        raise ValueError("pktmon: no packet line in the capture (empty or not etl2txt output)")
    return CaptureSummary(
        capture_id=capture_id,
        host_os="Windows",
        tool="pktmon",
        window_start=window_start,
        window_end=window_end,
        interfaces=list(interfaces),
        filter=filter_expr,
        compose_cidrs=[str(n) for n in compose_nets],
        non_local_packets=non_local,
        host_background_packets=host_bg,
        edge_drop_counter=edge_drop_counter,
        file_sha256=digest,
    )


_WF_REQUIRED_FIELDS: Final = ("action", "src-ip", "dst-ip", "path")
_WF_ACTIONS: Final = frozenset({"ALLOW", "DROP"})


def summarise_wf_log(
    log_path: Path | str,
    compose_cidrs: Sequence[str],
    *,
    capture_id: str,
    window_start: datetime,
    window_end: datetime,
    interfaces: Sequence[str] = ("allprofiles",),
    filter_expr: str = "netsh advfirewall logging",
    edge_drop_counter: int | None = None,
) -> CaptureSummary:
    """Parse Windows Firewall W3C `pfirewall.log` into `CaptureSummary` (§P.3.12).

    The `#Fields:` header is required (it is what proves an empty log is a firewall log); every
    entry line must carry all header fields, an ALLOW/DROP action and parseable addresses."""
    content, digest = _read_text_and_hash(log_path)
    compose_nets = _compose_networks(compose_cidrs)
    fields: list[str] | None = None
    non_local = 0
    host_bg = 0
    dropped_compose = 0
    saw_drop = False

    for raw in content.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#Fields:"):
            parsed = [f.lower() for f in line.removeprefix("#Fields:").split()]
            missing = [f for f in _WF_REQUIRED_FIELDS if f not in parsed]
            if missing:
                raise ValueError(f"wf_log: #Fields header lacks {', '.join(missing)}")
            fields = parsed
            continue
        if line.startswith("#"):
            continue
        if fields is None:
            raise ValueError("wf_log: entry before any #Fields header (not a pfirewall.log)")
        parts = line.split()
        if len(parts) < len(fields):
            raise ValueError(f"wf_log: truncated entry {line[:120]!r}")
        col_map = dict(zip(fields, parts, strict=False))
        action = col_map["action"].upper()
        if action not in _WF_ACTIONS:
            raise ValueError(f"wf_log: unrecognised action {action[:40]!r}")
        try:
            src_ip = ipaddress.ip_address(col_map["src-ip"])
            dst_ip = ipaddress.ip_address(col_map["dst-ip"])
        except ValueError as exc:
            raise ValueError(f"wf_log: unparseable address in {line[:120]!r}") from exc
        if col_map["path"].upper() == "RECEIVE":
            continue
        if _is_local_dst(dst_ip):
            continue
        from_compose = _in_networks(src_ip, compose_nets)
        if action == "DROP":
            saw_drop = True
            if from_compose:
                dropped_compose += 1
            continue
        if from_compose:
            non_local += 1
        else:
            host_bg += 1

    if fields is None:
        raise ValueError("wf_log: no #Fields header (empty or not a pfirewall.log)")
    effective_drops = edge_drop_counter
    if effective_drops is None and saw_drop:
        effective_drops = dropped_compose
    return CaptureSummary(
        capture_id=capture_id,
        host_os="Windows",
        tool="wf_log",
        window_start=window_start,
        window_end=window_end,
        interfaces=list(interfaces),
        filter=filter_expr,
        compose_cidrs=[str(n) for n in compose_nets],
        non_local_packets=non_local,
        host_background_packets=host_bg,
        edge_drop_counter=effective_drops,
        file_sha256=digest,
    )
