"""deploy/images/probe.sh (DOC3-private_deployment §P.3.5 RT-02/03/04; probe schema v1; 12c).

Runs the real script with bash on fake route tables; the connect and DNS checks are replaced by
small hook scripts, so nothing here opens a socket or resolves a name."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest

from tests.unit.deployment.dp_helpers import REPO_ROOT

IMAGES = REPO_ROOT / "deploy" / "images"
PROBE = IMAGES / "probe.sh"
BASH = shutil.which("bash") or "/bin/bash"

HEADER = "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT"
SUBNET_ROW = "eth0\t0014A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0"
DEFAULT_ROW = "eth0\t00000000\t0114A8C0\t0003\t0\t0\t0\t00000000\t0\t0\t0"
V1_KEYS = {
    "schema",
    "service",
    "ts",
    "default_route",
    "egress_unreachable",
    "dns_blocked",
    "env_present",
    "ok",
}


def _hook(path: Path, body: str) -> Path:
    path.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class Probe:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.out = tmp / "probes"
        self.out.mkdir()
        self.route = tmp / "route"
        self.route.write_text(f"{HEADER}\n{SUBNET_ROW}\n", encoding="utf-8")
        self.unreachable = _hook(
            tmp / "connect_unreachable", 'echo "bash: connect: Network is unreachable" >&2; exit 1'
        )
        self.dns_fails = _hook(tmp / "dns_fails", "exit 2")
        self.env: dict[str, str] = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "PROBE_SERVICE": "checker",
            "PROBE_OUT_DIR": str(self.out),
            "PROBE_ROUTE_FILE": str(self.route),
            "PROBE_CONNECT_CMD": str(self.unreachable),
            "PROBE_DNS_CMD": str(self.dns_fails),
        }

    def run(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [BASH, str(PROBE), *args],
            env={**self.env, **env},
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

    def record(self, service: str = "checker") -> dict[str, Any]:
        return cast(dict[str, Any], json.loads((self.out / f"{service}.json").read_text("utf-8")))


@pytest.fixture
def probe(tmp_path: Path) -> Probe:
    return Probe(tmp_path)


def test_scripts_parse_with_bash_n() -> None:
    for script in (PROBE, IMAGES / "llm-entrypoint.sh"):
        proc = subprocess.run(
            [BASH, "-n", str(script)], capture_output=True, text=True, check=False
        )
        assert proc.returncode == 0, proc.stderr
        assert script.stat().st_mode & stat.S_IXUSR, f"{script.name} is not executable"


def test_clean_container_writes_an_ok_v1_record(probe: Probe) -> None:
    proc = probe.run(
        "--once",
        PROBE_REQUIRED_ENV="HF_HUB_OFFLINE,TRANSFORMERS_OFFLINE",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
    )
    assert proc.returncode == 0, proc.stderr
    rec = probe.record()
    assert set(rec) == V1_KEYS
    assert rec["schema"] == 1
    assert rec["service"] == "checker"
    assert rec["default_route"] is False
    assert rec["egress_unreachable"] is True
    assert rec["dns_blocked"] is True
    assert rec["env_present"] == {"HF_HUB_OFFLINE": True, "TRANSFORMERS_OFFLINE": True}
    assert rec["ok"] is True
    ts = datetime.fromisoformat(rec["ts"])
    assert ts.tzinfo is not None
    assert abs(datetime.now(UTC) - ts) < timedelta(minutes=5)
    assert sorted(p.name for p in probe.out.iterdir()) == ["checker.json"]  # no temp file left


@pytest.mark.parametrize(
    ("table", "case"),
    [
        (f"{HEADER}\n{SUBNET_ROW}\n{DEFAULT_ROW}\n", "default route present"),
        ("", "empty file"),
        (f"{SUBNET_ROW}\n", "no header"),
        (f"{HEADER}\neth0\tZZZZZZZZ\t00000000\t0001\n", "non-hex destination"),
        (f"{HEADER}\neth0\t0014A8C0\n", "short row"),
        (
            f"{HEADER}\n{SUBNET_ROW}\neth1\t00000000\t0101A8C0\t0003",
            "default route, no final newline",
        ),
    ],
)
def test_default_route_or_unreadable_table_fails_closed(
    probe: Probe, table: str, case: str
) -> None:
    probe.route.write_text(table, encoding="utf-8")
    proc = probe.run("--once")
    assert proc.returncode == 10, (case, proc.stderr)
    rec = probe.record()
    assert rec["default_route"] is True, case
    assert rec["ok"] is False, case


def test_missing_route_file_fails_closed(probe: Probe) -> None:
    proc = probe.run("--once", PROBE_ROUTE_FILE=str(probe.tmp / "absent"))
    assert proc.returncode == 10
    assert probe.record()["default_route"] is True


def test_header_only_table_has_no_default_route(probe: Probe) -> None:
    probe.route.write_text(HEADER + "\n", encoding="utf-8")
    assert probe.run("--once").returncode == 0
    assert probe.record()["default_route"] is False


@pytest.mark.parametrize(
    ("body", "case"),
    [
        ("exit 0", "connect succeeded"),
        ('echo "timed out" >&2; exit 124', "timeout is not unreachable"),
        ('echo "Connection refused" >&2; exit 1', "refused means a route exists"),
        ('echo "Network is unreachable"; exit 0', "message but success"),
    ],
)
def test_egress_unreachable_only_on_network_unreachable(probe: Probe, body: str, case: str) -> None:
    hook = _hook(probe.tmp / "connect_other", body)
    proc = probe.run("--once", PROBE_CONNECT_CMD=str(hook))
    assert proc.returncode == 1, case
    rec = probe.record()
    assert rec["egress_unreachable"] is False, case
    assert rec["ok"] is False, case


def test_connect_hook_gets_the_documentation_address(probe: Probe) -> None:
    seen = probe.tmp / "connect_args"
    hook = _hook(
        probe.tmp / "connect_rec",
        f'echo "$@" > "{seen}"; echo "Network is unreachable" >&2; exit 1',
    )
    assert probe.run("--once", PROBE_CONNECT_CMD=str(hook)).returncode == 0
    assert seen.read_text(encoding="utf-8").split() == ["192.0.2.1", "443"]


def test_resolving_name_means_dns_not_blocked(probe: Probe) -> None:
    seen = probe.tmp / "dns_args"
    hook = _hook(probe.tmp / "dns_ok", f'echo "$@" > "{seen}"; echo 93.184.215.14; exit 0')
    proc = probe.run("--once", PROBE_DNS_CMD=str(hook))
    assert proc.returncode == 1
    rec = probe.record()
    assert rec["dns_blocked"] is False
    assert rec["ok"] is False
    assert seen.read_text(encoding="utf-8").split() == ["example.com"]


def test_env_presence_never_values(probe: Probe) -> None:
    proc = probe.run(
        "--once",
        PROBE_REQUIRED_ENV="SET_ONE EMPTY_ONE, MISSING_ONE",
        SET_ONE="s3cr3t-value",
        EMPTY_ONE="",
    )
    assert proc.returncode == 1
    rec = probe.record()
    assert rec["env_present"] == {"SET_ONE": True, "EMPTY_ONE": False, "MISSING_ONE": False}
    assert rec["ok"] is False
    assert "s3cr3t-value" not in (probe.out / "checker.json").read_text(encoding="utf-8")


def test_no_required_env_gives_an_empty_object(probe: Probe) -> None:
    assert probe.run("--once").returncode == 0
    assert probe.record()["env_present"] == {}


def _weights_env(path: Path, match: str = "1") -> dict[str, str]:
    st = path.stat()
    return {
        "PROBE_SERVICE": "llm",
        "PROBE_WEIGHTS_FILE": str(path),
        "PROBE_WEIGHTS_SHA256": "a" * 64,
        "PROBE_WEIGHTS_SIZE": str(st.st_size),
        "PROBE_WEIGHTS_MTIME": str(int(st.st_mtime)),
        "PROBE_WEIGHTS_MATCH": match,
    }


def test_weights_block_reports_the_start_hash_and_current_stat(probe: Probe) -> None:
    gguf = probe.tmp / "m.gguf"
    gguf.write_bytes(b"test")
    env = _weights_env(gguf)
    assert probe.run("--once", **env).returncode == 0
    rec = probe.record("llm")
    assert set(rec) == {*V1_KEYS, "weights"}
    assert rec["weights"] == {
        "file": "m.gguf",
        "size": 4,
        "mtime": int(gguf.stat().st_mtime),
        "sha256": "a" * 64,
        "match": True,
    }
    assert rec["ok"] is True
    assert probe.run("--once", **_weights_env(gguf, match="0")).returncode == 1
    rec = probe.record("llm")
    assert rec["weights"]["match"] is False
    assert rec["ok"] is False


@pytest.mark.parametrize("change", ["touch", "rewrite", "delete"])
def test_weights_changed_after_start_turn_match_false(probe: Probe, change: str) -> None:
    gguf = probe.tmp / "m.gguf"
    gguf.write_bytes(b"test")
    env = _weights_env(gguf)
    if change == "touch":
        os.utime(gguf, (1_600_000_000, 1_600_000_000))
    elif change == "rewrite":
        gguf.write_bytes(b"tested")
        start = int(env["PROBE_WEIGHTS_MTIME"])
        os.utime(gguf, (start, start))  # same mtime, new size
    else:
        gguf.unlink()
    assert probe.run("--once", **env).returncode == 1
    w = probe.record("llm")["weights"]
    assert w["match"] is False
    assert w["sha256"] == "a" * 64  # the start-time hash is kept
    expected = {"touch": (4, 1_600_000_000), "rewrite": (6, int(env["PROBE_WEIGHTS_MTIME"]))}
    assert (w["size"], w["mtime"]) == expected.get(change, (0, 0))
    assert probe.record("llm")["ok"] is False


def test_loop_notices_weights_changed_between_rounds(probe: Probe) -> None:
    gguf = probe.tmp / "m.gguf"
    gguf.write_bytes(b"test")
    env = {**probe.env, **_weights_env(gguf), "PROBE_INTERVAL_S": "1"}
    sleeper = subprocess.Popen(["sleep", "30"])
    loop = subprocess.Popen([BASH, str(PROBE), "--watch-pid", str(sleeper.pid)], env=env)
    record = probe.out / "llm.json"
    try:
        deadline = time.monotonic() + 10
        while not record.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert probe.record("llm")["weights"]["match"] is True
        os.utime(gguf, (1_600_000_000, 1_600_000_000))
        deadline = time.monotonic() + 10
        while probe.record("llm")["weights"]["match"] and time.monotonic() < deadline:
            time.sleep(0.1)
        rec = probe.record("llm")
        assert rec["weights"]["match"] is False
        assert rec["weights"]["mtime"] == 1_600_000_000
        assert rec["ok"] is False
    finally:
        sleeper.kill()
        sleeper.wait()
    assert loop.wait(timeout=10) == 0


@pytest.mark.parametrize(
    ("args", "env"),
    [
        (("--once",), {"PROBE_SERVICE": ""}),
        (("--once",), {"PROBE_SERVICE": "../etc"}),
        (("--once",), {"PROBE_REQUIRED_ENV": "OK BAD-NAME"}),
        (("--once",), {"PROBE_REQUIRED_ENV": "X;rm"}),
        (
            ("--once",),
            {
                "PROBE_WEIGHTS_FILE": '/models/../x"y',
                "PROBE_WEIGHTS_SHA256": "a" * 64,
                "PROBE_WEIGHTS_SIZE": "1",
                "PROBE_WEIGHTS_MTIME": "1",
            },
        ),
        (
            ("--once",),
            {
                "PROBE_WEIGHTS_FILE": "/models/m.gguf",
                "PROBE_WEIGHTS_SHA256": "A" * 64,
                "PROBE_WEIGHTS_SIZE": "1",
                "PROBE_WEIGHTS_MTIME": "1",
            },
        ),
        (
            ("--once",),
            {
                "PROBE_WEIGHTS_FILE": "/models/m.gguf",
                "PROBE_WEIGHTS_SHA256": "a" * 64,
                "PROBE_WEIGHTS_SIZE": "",
                "PROBE_WEIGHTS_MTIME": "1",
            },
        ),
        (("--bogus",), {}),
        (("--watch-pid",), {}),
        (("--watch-pid", "abc"), {}),
        ((), {"PROBE_INTERVAL_S": "0"}),
    ],
)
def test_usage_and_config_errors_exit_2_without_writing(
    probe: Probe, args: tuple[str, ...], env: dict[str, str]
) -> None:
    proc = probe.run(*args, **env)
    assert proc.returncode == 2, proc.stderr
    assert list(probe.out.iterdir()) == []


def test_unwritable_out_dir_exits_3(probe: Probe) -> None:
    proc = probe.run("--once", PROBE_OUT_DIR=str(probe.tmp / "no" / "such" / "dir"))
    assert proc.returncode == 3
    assert "cannot write" in proc.stderr


def test_loop_stops_when_the_watched_pid_is_gone(probe: Probe) -> None:
    gone = subprocess.Popen(["true"])
    gone.wait()
    proc = probe.run("--watch-pid", str(gone.pid), PROBE_INTERVAL_S="1")
    assert proc.returncode == 0
    assert list(probe.out.iterdir()) == []


def test_loop_writes_while_the_watched_pid_lives(probe: Probe) -> None:
    sleeper = subprocess.Popen(["sleep", "30"])
    loop = subprocess.Popen(
        [BASH, str(PROBE), "--watch-pid", str(sleeper.pid)],
        env={**probe.env, "PROBE_INTERVAL_S": "1"},
    )
    try:
        deadline = datetime.now(UTC) + timedelta(seconds=10)
        while not (probe.out / "checker.json").exists() and datetime.now(UTC) < deadline:
            time.sleep(0.1)
        assert probe.record()["ok"] is True
    finally:
        sleeper.kill()
        sleeper.wait()
    assert loop.wait(timeout=10) == 0
