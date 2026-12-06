"""deploy/host/*.sh, deploy/egress/hostfacts.sh and probe.sh's gpu/IPv6 facts
(DOC3-private_deployment §P.3.10, §P.3.7 profile switch, §P.7 #20/#21) on a fake host
(`host_fakes`): fake docker, sudo, firewall, curl and llama-server. The files the scripts write
are fed to the Python posture readers (RT-02, RT-07, RT-08, RT-10). Nothing real runs."""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from amber.deployment.models import PostureInputs
from amber.deployment.posture import rt02_route, rt07_ports, rt08_gpu, rt10_edge_drop
from amber.deployment.posture.hostfacts import COMPOSE_PS, read_hostfact
from amber.deployment.posture.probes import read_probe
from tests.integration.deployment.host_fakes import BASH, DEPLOY, REPO_ROOT, Host, kill
from tests.unit.deployment.posture_rig import HOSTFACTS_MAX, PROBE_MAX, inputs

HOST = DEPLOY / "host"
UP, DOWN, CHECK, SWITCH = (
    HOST / f"{n}.sh" for n in ("private-up", "private-down", "private-check", "switch-profile")
)
HOSTFACTS = DEPLOY / "egress" / "hostfacts.sh"
PROBE = DEPLOY / "images" / "probe.sh"
PS_ROWS: list[dict[str, Any]] = [
    {
        "Service": "ui",
        "Publishers": [
            {"URL": "127.0.0.1", "TargetPort": 3000, "PublishedPort": 3000, "Protocol": "tcp"}
        ],
    },
    {"Service": "api", "Publishers": None},
    {"Service": "llm", "Publishers": []},
]
WEIGHTS = b"synthetic gguf"
WEIGHTS_SHA = hashlib.sha256(WEIGHTS).hexdigest()


@pytest.fixture
def linux(tmp_path: Path) -> Iterator[Host]:
    host = Host(tmp_path, "Linux")
    (host.dir / "ps.out").write_text("\n".join(json.dumps(r) for r in PS_ROWS) + "\n")
    yield host
    host.stop_background()


@pytest.fixture
def mac(tmp_path: Path) -> Iterator[Host]:
    host = Host(tmp_path, "Darwin")
    (host.dir / "ps.out").write_text(json.dumps(PS_ROWS) + "\n")
    (host.home / "weights").mkdir()
    (host.home / "weights" / "model.gguf").write_bytes(WEIGHTS)
    with host.env_file.open("a") as fh:
        fh.write(f"MODEL_FILE=model.gguf\nMODEL_SHA256='sha256:{WEIGHTS_SHA}'\nCTX_TOKENS=8192\n")
    host.env["AMBER_PYTHON"] = sys.executable
    yield host
    host.stop_background()


def _now_inputs(host: Host) -> PostureInputs:
    return replace(
        inputs(host.home),
        now=datetime.now(UTC),
        hostfacts_dir=host.home / "hostfacts",
        probe_dir=host.home / "probes",
    )


def _docker(host: Host) -> list[str]:
    return host.calls("docker")


def _cli(host: Host) -> list[str]:
    return [c for c in _docker(host) if "amber.deployment.cli" in c]


# --- private-up -----------------------------------------------------------------------------


def test_linux_up_installs_rule_starts_stack_writes_facts_and_checks(linux: Host) -> None:
    proc = linux.run(UP)
    assert proc.returncode == 0, proc.stderr
    assert "Console: http://127.0.0.1:3000" in proc.stdout
    calls = linux.calls()
    first_up = next(i for i, c in enumerate(calls) if " up -d --wait" in c)
    first_insert = next(i for i, c in enumerate(calls) if c.startswith("iptables -I"))
    first_check = next(i for i, c in enumerate(calls) if c.endswith("amber.deployment.cli check"))
    assert first_insert < first_up < first_check  # rule before the stack, check last
    assert any(c.startswith("sudo env ") and "edge_rule.sh install" in c for c in calls)
    up = calls[first_up]
    assert f"-f {DEPLOY}/private.yml --env-file {linux.env_file} up -d --wait" in up
    assert "private.macos.yml" not in up
    assert "DEV MODE" not in proc.stderr
    assert _cli(linux)[-1].endswith(
        "compose -f " + f"{DEPLOY}/private.yml --env-file {linux.env_file}"
        " exec -T api python -m amber.deployment.cli check"
    )
    facts = _now_inputs(linux)
    assert rt07_ports.check(facts).result == "pass"
    assert rt10_edge_drop.check(facts).result == "pass"
    assert json.loads((linux.home / "hostfacts" / "runtime.json").read_text())["runtime"] == (
        "docker_linux_nvidia_ctk"
    )
    assert (linux.home / "requests").is_dir()


@pytest.mark.parametrize(("check_rc", "code"), [("1", 1), ("2", 2), ("137", 2)])
def test_up_exit_follows_the_check(linux: Host, check_rc: str, code: int) -> None:
    proc = linux.run(UP, FAKE_CHECK_RC=check_rc)
    assert proc.returncode == code
    assert "Console:" not in proc.stdout


def test_up_stops_before_the_stack_when_the_rule_fails(linux: Host) -> None:
    proc = linux.run(UP, FAKE_IPTABLES_FAIL="1")
    assert proc.returncode == 3
    assert not any(" up -d" in c for c in _docker(linux))
    assert _cli(linux) == []


def test_up_refuses_without_amber_home(linux: Host) -> None:
    linux.env_file.write_text("AMBER_HOME=<absolute path>\n")
    assert linux.run(UP).returncode == 2
    assert linux.calls() == []


def test_mac_up_is_dev_mode_with_native_llama_server_and_no_rule(mac: Host) -> None:
    proc = mac.run(UP)
    assert proc.returncode == 0, proc.stderr
    assert "DEV MODE: NOT A PROOF" in proc.stderr
    for tool in ("iptables", "nft", "sudo"):
        assert mac.calls(tool) == [], tool
    pid = (mac.home / "run" / "llama-server.pid").read_text().strip()
    assert pid.isdigit()
    up = next(c for c in _docker(mac) if " up -d --wait" in c)
    assert f"-f {DEPLOY}/private.yml -f {DEPLOY}/private.macos.yml" in up
    facts = _now_inputs(mac)
    assert rt07_ports.check(facts).result == "pass"
    assert not (mac.home / "hostfacts" / "runtime.json").exists()
    assert not (mac.home / "hostfacts" / "edge_rule.json").exists()
    assert rt10_edge_drop.check(facts).detail == "runtime_missing"  # fails closed in dev mode
    _wait_for(lambda: bool(mac.calls("llama-server")))
    args = mac.calls("llama-server")[0].split()
    assert args[args.index("--host") + 1] == "127.0.0.1"
    assert args[args.index("-m") + 1] == str(mac.home / "weights" / "model.gguf")
    for flag in ("-ngl", "--jinja", "--offline", "--metrics", "--no-ui"):
        assert flag in args
    assert not any(a.startswith(("-hf", "--hf")) for a in args)


def test_mac_up_refuses_a_weights_hash_mismatch(mac: Host) -> None:
    (mac.home / "weights" / "model.gguf").write_bytes(b"swapped")
    proc = mac.run(UP)
    assert proc.returncode == 3
    assert "mismatch" in proc.stderr
    assert not (mac.home / "run" / "llama-server.pid").exists()
    assert _docker(mac) == []


# --- private-down / private-check -----------------------------------------------------------


def _sleeper(path: Path) -> subprocess.Popen[bytes]:
    proc = subprocess.Popen(["sleep", "60"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{proc.pid}\n")
    return proc


def test_linux_down_stops_refresher_and_removes_the_rule(linux: Host) -> None:
    refresher = _sleeper(linux.home / "hostfacts" / "refresher.pid")
    proc = linux.run(DOWN)
    assert proc.returncode == 0, proc.stderr
    assert refresher.wait(timeout=5) != 0
    assert not (linux.home / "hostfacts" / "refresher.pid").exists()
    assert any(c.endswith(" down") for c in _docker(linux))
    assert any("edge_rule.sh remove" in c for c in linux.calls("sudo"))


def test_linux_down_keep_rule(linux: Host) -> None:
    proc = linux.run(DOWN, KEEP_RULE="1")
    assert proc.returncode == 0, proc.stderr
    assert not any("edge_rule.sh remove" in c for c in linux.calls("sudo"))
    assert linux.calls("iptables") == []


def test_mac_down_stops_the_native_server(mac: Host) -> None:
    server = _sleeper(mac.home / "run" / "llama-server.pid")
    proc = mac.run(DOWN)
    assert proc.returncode == 0, proc.stderr
    assert server.wait(timeout=5) != 0
    assert "DEV MODE: NOT A PROOF" in proc.stderr
    assert mac.calls("sudo") == []


@pytest.mark.parametrize(("check_rc", "code"), [("0", 0), ("1", 1), ("2", 2), ("126", 2)])
def test_check_refreshes_facts_and_returns_the_check_code(
    linux: Host, check_rc: str, code: int
) -> None:
    proc = linux.run(CHECK, FAKE_CHECK_RC=check_rc)
    assert proc.returncode == code
    assert (linux.home / "hostfacts" / "compose_ps.json").exists()
    assert len(_cli(linux)) == 1


# --- hostfacts.sh ---------------------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["ndjson", "array", "empty"])
def test_compose_ps_formats_become_a_services_list(linux: Host, fmt: str) -> None:
    body = {
        "ndjson": "\n".join(json.dumps(r) for r in PS_ROWS) + "\n",
        "array": json.dumps(PS_ROWS),
        "empty": "",
    }[fmt]
    (linux.dir / "ps.out").write_text(body)
    proc = linux.run(HOSTFACTS, "--once", AMBER_FW_BACKEND="iptables")
    assert proc.returncode == 0, proc.stderr
    fact = read_hostfact(
        linux.home / "hostfacts", COMPOSE_PS, now=datetime.now(UTC), max_age_s=HOSTFACTS_MAX
    )
    assert fact.state == "fresh"
    assert len(fact.data["services"]) == (0 if fmt == "empty" else 3)


def test_published_non_loopback_port_reaches_rt07_as_a_failure(linux: Host) -> None:
    rows: list[dict[str, Any]] = [
        *PS_ROWS,
        {
            "Service": "api",
            "Publishers": [
                {"URL": "0.0.0.0", "TargetPort": 8000, "PublishedPort": 8000, "Protocol": "tcp"}
            ],
        },
    ]
    (linux.dir / "ps.out").write_text(json.dumps(rows))
    assert linux.run(HOSTFACTS, AMBER_FW_BACKEND="iptables").returncode == 0
    result = rt07_ports.check(_now_inputs(linux))
    assert (result.result, result.detail) == ("fail", "non_loopback_publish")


def test_unreadable_compose_ps_is_not_written(linux: Host) -> None:
    proc = linux.run(HOSTFACTS, "--once", FAKE_PS_RC="1", AMBER_FW_BACKEND="iptables")
    assert proc.returncode == 1
    assert not (linux.home / "hostfacts" / "compose_ps.json").exists()
    assert rt07_ports.check(_now_inputs(linux)).detail == "compose_ps_missing"


def test_docker_desktop_on_plain_linux_has_no_runtime_value(linux: Host) -> None:
    (linux.home / "hostfacts").mkdir()
    (linux.home / "hostfacts" / "runtime.json").write_text('{"ts": "x", "runtime": "native"}')
    proc = linux.run(HOSTFACTS, FAKE_DOCKER_OS="Docker Desktop", AMBER_FW_BACKEND="iptables")
    assert proc.returncode == 0, proc.stderr
    assert not (linux.home / "hostfacts" / "runtime.json").exists()


def test_refresher_loop_writes_its_pid_and_stops_on_term(linux: Host) -> None:
    loop = subprocess.Popen(
        [BASH, str(HOSTFACTS), "--loop"],
        env={**linux.env, "AMBER_FW_BACKEND": "iptables", "HOSTFACTS_INTERVAL_S": "1"},
    )
    pidfile = linux.home / "hostfacts" / "refresher.pid"
    try:
        _wait_for(
            lambda: pidfile.exists() and (linux.home / "hostfacts" / "edge_rule.json").exists()
        )
        assert pidfile.read_text().strip() == str(loop.pid)
    finally:
        kill(str(loop.pid))
    assert loop.wait(timeout=5) == 0


# --- switch-profile -------------------------------------------------------------------------


def _health(host: Host, *bodies: str) -> None:
    for i, body in enumerate(bodies, start=1):
        (host.dir / f"health.{i}").write_text(body)
    (host.dir / "health.last").write_text(bodies[-1])


def _restarted(host: Host) -> bool:
    return any(" up -d --wait" in c for c in _docker(host))


def test_switch_waits_idle_reverifies_then_restarts(linux: Host) -> None:
    _health(
        linux,
        '{"status":"ok","active_runs":2}',
        '{"status":"ok","active_runs":1}',
        '{"status":"ok","active_runs":0}',
    )
    proc = linux.run(SWITCH, "private", SWITCH_POLL_S="1")
    assert proc.returncode == 0, proc.stderr
    verifies = [c for c in _cli(linux) if "verify-switch" in c]
    assert len(verifies) == 2
    assert verifies[0].endswith("verify-switch --request /var/amber/requests/switch_request.json")
    assert len(linux.calls("curl")) == 3
    assert "http://127.0.0.1:3000/api/v1/health" in linux.calls("curl")[0]
    calls = linux.calls()
    second_verify = max(i for i, c in enumerate(calls) if "verify-switch" in c)
    down = next(i for i, c in enumerate(calls) if c.endswith(" down"))
    assert second_verify < down
    assert _restarted(linux)
    assert not any("edge_rule.sh remove" in c for c in linux.calls("sudo"))  # KEEP_RULE=1


def test_switch_refuses_a_target_without_a_compose_file(linux: Host) -> None:
    proc = linux.run(SWITCH, "cloud")
    assert proc.returncode == 1
    assert "no compose file for profile 'cloud'" in proc.stderr
    assert linux.calls() == []


@pytest.mark.parametrize(
    ("env", "code"),
    [
        ({"FAKE_VERIFY_RCS": "1"}, 1),
        ({"FAKE_VERIFY_RCS": "2"}, 2),
        ({"FAKE_VERIFY_OUT": "hybrid"}, 1),
        ({"FAKE_VERIFY_OUT": ""}, 1),
        ({"FAKE_VERIFY_RCS": "0 1"}, 1),  # decision expired while waiting
    ],
)
def test_switch_never_restarts_when_verification_fails(
    linux: Host, env: dict[str, str], code: int
) -> None:
    _health(linux, '{"active_runs":0}')
    proc = linux.run(SWITCH, "private", **env)
    assert proc.returncode == code, proc.stderr
    assert not _restarted(linux)
    assert not any(c.endswith(" down") for c in _docker(linux))


@pytest.mark.parametrize(
    "body",
    [
        None,
        '{"status":"ok"}',
        '{"active_runs":"0"}',
        '{"active_runs":0.5}',
        '{"active_runs":0,"x":{"active_runs":0}}',
    ],
)
def test_switch_stops_when_active_runs_cannot_be_read(linux: Host, body: str | None) -> None:
    if body is not None:
        _health(linux, body)
    proc = linux.run(SWITCH, "private")
    assert proc.returncode == 2
    assert "cannot read active_runs" in proc.stderr
    assert not _restarted(linux)


def test_switch_gives_up_while_runs_stay_active(linux: Host) -> None:
    _health(linux, '{"active_runs":1}')
    proc = linux.run(SWITCH, "private", SWITCH_WAIT_S="0")
    assert proc.returncode == 4
    assert not _restarted(linux)


@pytest.mark.parametrize("args", [(), ("Private",), ("private", "extra")])
def test_switch_usage(linux: Host, args: tuple[str, ...]) -> None:
    assert linux.run(SWITCH, *args).returncode == 2
    assert linux.calls() == []


# --- probe.sh: gpu list (RT-08) and IPv6 default route (RT-02) -------------------------------

ROUTE = (
    "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
    "eth0\t0014A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\n"
)
ZERO = "0" * 32


def _v6(dest: str, plen: str, gw: str, flags: str, iface: str) -> str:
    """One /proc/net/ipv6_route row: dest plen src splen next_hop metric refcnt use flags dev."""
    return f"{dest} {plen} {ZERO} 00 {gw} 00000100 00000001 00000000 {flags} {iface}\n"


V6_LOCAL = _v6("fe80" + "0" * 28, "40", ZERO, "00000001", "eth0")
V6_REJECT = _v6(ZERO, "00", ZERO, "00200200", "lo")
V6_DEFAULT = _v6(ZERO, "00", "fe80" + "0" * 27 + "1", "00000003", "eth0")


def _probe(
    host: Host, service: str, v6: str | None, **env: str
) -> subprocess.CompletedProcess[str]:
    netdir = host.dir / f"net_{service}"
    netdir.mkdir(exist_ok=True)
    (netdir / "route").write_text(ROUTE)
    if v6 is not None:
        (netdir / "ipv6_route").write_text(v6)
    unreachable = host.dir / "unreachable"
    unreachable.write_text(
        '#!/usr/bin/env bash\necho "connect: Network is unreachable" >&2\nexit 1\n'
    )
    unreachable.chmod(0o755)
    nodns = host.dir / "nodns"
    nodns.write_text("#!/usr/bin/env bash\nexit 2\n")
    nodns.chmod(0o755)
    return host.run(
        PROBE,
        "--once",
        PROBE_SERVICE=service,
        PROBE_OUT_DIR=str(host.home / "probes"),
        PROBE_ROUTE_FILE=str(netdir / "route"),
        PROBE_CONNECT_CMD=str(unreachable),
        PROBE_DNS_CMD=str(nodns),
        **env,
    )


@pytest.fixture
def probes(linux: Host) -> Host:
    (linux.home / "probes").mkdir()
    return linux


def _llm(host: Host) -> dict[str, object]:
    return dict(
        read_probe(host.home / "probes", "llm", now=datetime.now(UTC), max_age_s=PROBE_MAX).data
    )


def test_gpu_rows_reach_rt08(probes: Host) -> None:
    rows = "NVIDIA GeForce RTX 4090, 24564, 570.86.10\\nNVIDIA L4, 23034, 570.86.10\\n"
    assert _probe(probes, "llm", None, PROBE_GPU="1", FAKE_GPU_ROWS=rows).returncode == 0
    assert _llm(probes)["gpu"] == [
        {
            "name": "NVIDIA GeForce RTX 4090",
            "memory_total_mb": 24564,
            "driver_version": "570.86.10",
        },
        {"name": "NVIDIA L4", "memory_total_mb": 23034, "driver_version": "570.86.10"},
    ]
    assert (
        "nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits"
        in probes.calls("nvidia-smi")[0]
    )
    result = rt08_gpu.check(_now_inputs(probes))
    assert (result.result, result.observed["gpu_count"]) == ("pass", 2)


@pytest.mark.parametrize(
    ("env", "detail"),
    [
        ({}, "no_gpu_visible"),  # nvidia-smi fails (no driver)
        ({"FAKE_GPU_ROWS": ""}, "no_gpu_visible"),
        ({"FAKE_GPU_ROWS": "garbage without commas\\n"}, "gpu_fact_missing"),
        ({"FAKE_GPU_ROWS": 'Evil "GPU", 1, 1\\n'}, "pass"),
    ],
)
def test_gpu_failures_reach_rt08_as_fail(probes: Host, env: dict[str, str], detail: str) -> None:
    assert _probe(probes, "llm", None, PROBE_GPU="1", **env).returncode == 0
    result = rt08_gpu.check(_now_inputs(probes))
    if detail == "pass":
        assert result.result == "pass"
        assert _llm(probes)["gpu"] == [
            {"name": "Evil ?GPU?", "memory_total_mb": 1, "driver_version": "1"}
        ]
    else:
        assert (result.result, result.detail) == ("fail", detail)


def test_no_gpu_key_without_probe_gpu(probes: Host) -> None:
    assert _probe(probes, "checker", None, FAKE_GPU_ROWS="X, 1, 1\\n").returncode == 0
    rec = json.loads((probes.home / "probes" / "checker.json").read_text())
    assert "gpu" not in rec
    assert probes.calls("nvidia-smi") == []


@pytest.mark.parametrize(
    ("v6", "default_route"),
    [
        (None, False),  # no IPv6 table: no IPv6 stack
        (V6_LOCAL, False),
        (V6_LOCAL + V6_REJECT, False),  # the kernel's reject default is not a route out
        (V6_LOCAL + V6_DEFAULT, True),
        ("not a route table\n", True),
    ],
)
def test_ipv6_default_route_reaches_rt02(probes: Host, v6: str | None, default_route: bool) -> None:
    proc = _probe(probes, "llm", v6)
    assert proc.returncode == (10 if default_route else 0), proc.stderr
    assert _probe(probes, "checker", None).returncode == 0
    assert _llm(probes)["default_route"] is default_route
    result = rt02_route.check(_now_inputs(probes))
    assert result.result == ("fail" if default_route else "pass"), result.detail
    if default_route:
        assert result.detail == "llm_route_or_egress_open"


# --- Makefile (A13 targets) ------------------------------------------------------------------


@pytest.mark.parametrize("os_name", ["Darwin", "Linux"])
def test_private_smoke_dry_run_and_refusals(tmp_path: Path, os_name: str) -> None:
    host = Host(tmp_path, os_name)
    dry = subprocess.run(
        ["make", "-s", "private-smoke", "DRY_RUN=1", f"PY={sys.executable}"],
        cwd=REPO_ROOT,
        env=host.env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert dry.returncode == 0, dry.stderr
    assert '"dry_run": true' in dry.stdout
    assert "DRY RUN" in dry.stderr
    assert ("no decision report is written" in dry.stderr) is (os_name == "Darwin")

    live = subprocess.run(
        ["make", "-s", "private-smoke", f"PY={sys.executable}"],
        cwd=REPO_ROOT,
        env=host.env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert live.returncode != 0
    # The CLI reads the real host (`platform.system()`), not the faked `uname` on PATH, so the
    # DEV MODE refusal and the lock refusal depend on the simulated and the real host together.
    real_linux = platform.system() == "Linux"
    assert ("no decision report is written" in live.stderr) is (
        os_name == "Darwin" or not real_linux
    )
    assert ("protocol.lock is missing" in live.stderr) is (os_name == "Linux" and real_linux)


@pytest.mark.parametrize("os_name", ["Darwin", "Linux"])
def test_private_parity_needs_reference_box_runs(tmp_path: Path, os_name: str) -> None:
    """The compare step never starts or fakes the eval runs: without them it refuses, and on
    macOS it writes no decision report."""
    host = Host(tmp_path, os_name)
    proc = subprocess.run(
        ["make", "-s", "private-parity"],
        cwd=REPO_ROOT,
        env=host.env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert proc.returncode != 0
    assert ("no decision report is written" in proc.stderr) is (os_name == "Darwin")
    assert ("needs BASELINE" in proc.stderr) is (os_name == "Linux")


@pytest.mark.parametrize("os_name", ["Darwin", "Linux"])
def test_private_proof_dry_run_and_darwin_refusal(tmp_path: Path, os_name: str) -> None:
    host = Host(tmp_path, os_name)
    dry = subprocess.run(
        ["make", "-s", "private-proof", "DRY_RUN=1", f"PY={sys.executable}"],
        cwd=REPO_ROOT,
        env=host.env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert dry.returncode == 0, dry.stderr
    assert '"passed": true' in dry.stdout
    assert ("no decision report is written" in dry.stderr) is (os_name == "Darwin")

    if os_name == "Darwin":
        live = subprocess.run(
            ["make", "-s", "private-proof"],
            cwd=REPO_ROOT,
            env=host.env,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert live.returncode != 0
        assert "no decision report is written" in live.stderr


def _wait_for(cond: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.05)


CAPTURE_LINUX = DEPLOY / "proof" / "capture_linux.sh"


def _capture_fakes(host: Host, subnets: str) -> None:
    """Fakes the capture script needs beyond `fake_bin/`: `timeout`, `tcpdump`, `journalctl`, and
    a docker wrapper that answers `network ls` / `network inspect` with `subnets`."""
    fakes = {
        "timeout": 'printf "%s %s\\n" timeout "$*" >> "$FAKE_DIR/calls.log"\nshift\nexec "$@"\n',
        "tcpdump": (
            'printf "%s %s\\n" tcpdump "$*" >> "$FAKE_DIR/calls.log"\n'
            'while [ $# -gt 0 ]; do [ "$1" = -w ] && printf pcap > "$2"; shift; done\n'
        ),
        "journalctl": "exit 0\n",
    }
    (host.bin / "docker").rename(host.bin / "docker.base")
    fakes["docker"] = (
        'case "$*" in\n'
        '  "network ls -q") [ -n "$FAKE_SUBNETS" ] && echo net1 ;;\n'
        '  "network inspect "*) [ -n "$FAKE_SUBNETS" ] && echo "$FAKE_SUBNETS " ;;\n'
        '  *) exec "$(dirname "$0")/docker.base" "$@" ;;\n'
        "esac\n"
    )
    for name, body in fakes.items():
        path = host.bin / name
        path.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8")
        path.chmod(0o755)
    host.env["FAKE_SUBNETS"] = subnets


def test_capture_linux_requires_a_caller_set_duration(linux: Host, tmp_path: Path) -> None:
    _capture_fakes(linux, "172.28.0.0/16")
    proc = linux.run(CAPTURE_LINUX, "--out-dir", str(tmp_path / "cap"))
    assert proc.returncode == 2
    assert "--duration" in proc.stderr
    assert not linux.calls("tcpdump")
    bad = linux.run(CAPTURE_LINUX, "--out-dir", str(tmp_path / "cap"), "--duration", "1x")
    assert bad.returncode == 2
    assert not linux.calls("tcpdump")


def test_capture_linux_records_window_and_compose_cidrs(linux: Host, tmp_path: Path) -> None:
    _capture_fakes(linux, "172.28.0.0/16 fd00:28::/64")
    out = tmp_path / "cap"
    before = datetime.now(UTC).replace(microsecond=0)
    proc = linux.run(CAPTURE_LINUX, "--out-dir", str(out), "--duration", "7")
    after = datetime.now(UTC)
    assert proc.returncode == 0, proc.stderr
    assert any(c.startswith("timeout 7 ") for c in linux.calls("timeout"))
    assert (out / "compose_cidrs.txt").read_text(encoding="utf-8").split() == [
        "172.28.0.0/16",
        "fd00:28::/64",
    ]
    window = dict(
        line.split("=", 1)
        for line in (out / "capture_window.env").read_text(encoding="utf-8").splitlines()
    )
    start = datetime.fromisoformat(window["WINDOW_START"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(window["WINDOW_END"].replace("Z", "+00:00"))
    assert before <= start <= end <= after


def test_capture_linux_fails_when_docker_reports_no_subnet(linux: Host, tmp_path: Path) -> None:
    _capture_fakes(linux, "")
    out = tmp_path / "cap"
    proc = linux.run(CAPTURE_LINUX, "--out-dir", str(out), "--duration", "1")
    assert proc.returncode != 0
    assert "compose CIDR" in proc.stderr
