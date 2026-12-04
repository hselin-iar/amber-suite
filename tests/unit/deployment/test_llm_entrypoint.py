"""deploy/images/llm-entrypoint.sh (DOC3-private_deployment §P.3.11; PD-14 at start; 12c).

Runs the real entrypoint (and the real probe.sh beside it) with a fake `llama-server` on PATH
that records its arguments, a synthetic 4-byte weights file and fake route tables."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest

from tests.unit.deployment.dp_helpers import REPO_ROOT

ENTRYPOINT = REPO_ROOT / "deploy" / "images" / "llm-entrypoint.sh"
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "deployment" / "probe_llm.json"
BASH = shutil.which("bash") or "/bin/bash"
WEIGHTS = b"test"
SHA = hashlib.sha256(WEIGHTS).hexdigest()
HEADER = "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT"
SUBNET_ROW = "eth0\t0014A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0"
DEFAULT_ROW = "eth0\t00000000\t0114A8C0\t0003\t0\t0\t0\t00000000\t0\t0\t0"
DOC3_FLAGS = [
    "--host",
    "0.0.0.0",
    "--port",
    "8080",
    "-ngl",
    "all",
    "--parallel",
    "1",
    "-ctk",
    "q8_0",
    "-ctv",
    "q8_0",
    "--jinja",
    "--metrics",
    "--offline",
    "--reasoning-format",
    "auto",
]


def _exe(path: Path, body: str) -> Path:
    path.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class Box:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.models = tmp / "models"
        self.models.mkdir()
        (self.models / "model.gguf").write_bytes(WEIGHTS)
        self.probes = tmp / "probes"
        self.probes.mkdir()
        self.route = tmp / "route"
        self.route.write_text(f"{HEADER}\n{SUBNET_ROW}\n", encoding="utf-8")
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        self.argv = tmp / "server_argv"
        _exe(bin_dir / "llama-server", f'printf "%s\\n" "$@" > "{self.argv}"; exit 0')
        self.env: dict[str, str] = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}",
            "MODELS_DIR": str(self.models),
            "MODEL_FILE": "model.gguf",
            "MODEL_SHA256": SHA,
            "CTX_TOKENS": "8192",
            "PROBE_OUT_DIR": str(self.probes),
            "PROBE_ROUTE_FILE": str(self.route),
            "PROBE_INTERVAL_S": "1",
            "PROBE_CONNECT_CMD": str(
                _exe(tmp / "connect", 'echo "connect: Network is unreachable" >&2; exit 1')
            ),
            "PROBE_DNS_CMD": str(_exe(tmp / "dns", "exit 2")),
        }

    def run(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        # Output goes to files, not pipes: after exec, the probe loop beside the (fake) server
        # inherits stdout/stderr, and a pipe would stay open until that loop sees the pid gone.
        out, err = self.tmp / "stdout", self.tmp / "stderr"
        with out.open("w") as fo, err.open("w") as fe:
            proc = subprocess.run(
                [BASH, str(ENTRYPOINT), *args],
                env={**self.env, **env},
                stdout=fo,
                stderr=fe,
                check=False,
                timeout=60,
            )
        return subprocess.CompletedProcess(
            proc.args, proc.returncode, out.read_text("utf-8"), err.read_text("utf-8")
        )

    def server_args(self) -> list[str] | None:
        if not self.argv.exists():
            return None
        return self.argv.read_text(encoding="utf-8").splitlines()

    def record_missing(self) -> bool:
        return not (self.probes / "llm.json").exists()

    def record(self) -> dict[str, Any]:
        return cast(dict[str, Any], json.loads((self.probes / "llm.json").read_text("utf-8")))


@pytest.fixture
def box(tmp_path: Path) -> Box:
    return Box(tmp_path)


def test_match_execs_llama_server_with_the_doc3_flags(box: Box) -> None:
    proc = box.run()
    assert proc.returncode == 0, proc.stderr
    args = box.server_args()
    assert args is not None
    for flag in DOC3_FLAGS:
        assert flag in args, flag
    assert args[args.index("-m") + 1] == str(box.models / "model.gguf")
    assert args[args.index("-c") + 1] == "8192"
    assert not any(a.startswith(("-hf", "--hf")) or a == "--slot-save-path" for a in args)
    rec = box.record()
    assert rec["ok"] is True
    assert rec["env_present"] == {"MODEL_FILE": True, "MODEL_SHA256": True, "CTX_TOKENS": True}
    w = rec["weights"]
    assert w == {
        "file": "model.gguf",
        "size": 4,
        "mtime": int((box.models / "model.gguf").stat().st_mtime),
        "sha256": SHA,
        "match": True,
    }


def test_record_has_the_shape_of_the_shared_fixture(box: Box) -> None:
    assert box.run().returncode == 0
    rec = box.record()
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert set(rec) == set(fixture)
    assert set(rec["weights"]) == set(fixture["weights"])
    for key, value in fixture.items():
        assert type(rec[key]) is type(value), key
    for key, value in fixture["weights"].items():
        assert type(rec["weights"][key]) is type(value), key
    assert fixture["schema"] == 1
    assert fixture["service"] == "llm"


@pytest.mark.parametrize("expected", [f"sha256:{SHA}", SHA.upper(), f"sha256:{SHA.upper()}"])
def test_expected_hash_is_normalised(box: Box, expected: str) -> None:
    proc = box.run(MODEL_SHA256=expected)
    assert proc.returncode == 0, proc.stderr
    assert box.record()["weights"]["sha256"] == SHA


def test_mismatch_refuses_and_records_match_false(box: Box) -> None:
    proc = box.run(MODEL_SHA256="b" * 64)
    assert proc.returncode == 5
    assert "sha256 mismatch" in proc.stderr
    assert box.server_args() is None
    rec = box.record()
    assert rec["weights"]["match"] is False
    assert rec["weights"]["sha256"] == SHA
    assert rec["ok"] is False


def test_zero_placeholder_hash_never_matches(box: Box) -> None:
    assert box.run(MODEL_SHA256="0" * 64).returncode == 5
    assert box.server_args() is None


def test_default_route_refuses_before_hashing(box: Box) -> None:
    box.route.write_text(f"{HEADER}\n{SUBNET_ROW}\n{DEFAULT_ROW}\n", encoding="utf-8")
    proc = box.run()
    assert proc.returncode == 3
    assert "default route" in proc.stderr
    assert box.server_args() is None
    rec = box.record()
    assert rec["default_route"] is True
    assert "weights" not in rec


def test_unreadable_route_table_refuses(box: Box) -> None:
    box.route.write_text("", encoding="utf-8")
    assert box.run().returncode == 3
    assert box.server_args() is None


def test_no_dev_mode_switch_skips_the_default_route_refusal(box: Box) -> None:
    box.route.write_text(f"{HEADER}\n{DEFAULT_ROW}\n", encoding="utf-8")
    proc = box.run(AMBER_DEV_MODE="1")
    assert proc.returncode == 3, proc.stderr
    assert box.server_args() is None
    assert "AMBER_DEV_MODE" not in ENTRYPOINT.read_text(encoding="utf-8")


def test_default_route_at_the_second_probe_also_refuses(box: Box) -> None:
    # The DNS hook runs last in each probe round: after the first round it adds a default route,
    # so only the probe that records the weights sees it.
    marker = box.tmp / "first_round_done"
    flip = _exe(
        box.tmp / "dns_flip",
        f'[ -e "{marker}" ] || {{ touch "{marker}"; '
        f'printf "%s\\n" "{DEFAULT_ROW}" >> "{box.route}"; }}; exit 2',
    )
    proc = box.run(PROBE_DNS_CMD=str(flip))
    assert marker.exists()
    assert proc.returncode == 3, proc.stderr
    assert box.server_args() is None
    rec = box.record()
    assert rec["default_route"] is True
    assert rec["weights"]["match"] is True


def test_missing_weights_file(box: Box) -> None:
    proc = box.run(MODEL_FILE="absent.gguf")
    assert proc.returncode == 4
    assert box.server_args() is None
    assert box.record()["env_present"]["MODEL_FILE"] is True


@pytest.mark.parametrize(
    "env",
    [
        {"MODEL_FILE": "../model.gguf"},
        {"MODEL_FILE": "sub/model.gguf"},
        {"MODEL_FILE": '"x.gguf'},
        {"MODEL_FILE": ""},
        {"MODEL_SHA256": "abc"},
        {"MODEL_SHA256": "g" * 64},
        {"MODEL_SHA256": ""},
        {"CTX_TOKENS": "0"},
        {"CTX_TOKENS": "8k"},
    ],
)
def test_bad_configuration_exits_2(box: Box, env: dict[str, str]) -> None:
    proc = box.run(**env)
    assert proc.returncode == 2, proc.stderr
    assert box.server_args() is None


def test_missing_env_is_recorded_before_refusing(box: Box) -> None:
    env = dict(box.env)
    del env["MODEL_SHA256"]
    proc = subprocess.run(
        [BASH, str(ENTRYPOINT)], env=env, capture_output=True, text=True, check=False, timeout=60
    )
    assert proc.returncode == 2
    assert box.record()["env_present"]["MODEL_SHA256"] is False


@pytest.mark.parametrize(
    "args",
    [
        ("-hf", "org/repo"),
        ("--hf-repo", "org/repo"),
        ("-mu", "https://example.com/m.gguf"),
        ("--model-url=x",),
        ("-md", "/models/draft.gguf"),
        ("--lora", "/models/adapter.gguf"),
        ("--slot-save-path", "/tmp/slots"),
        ("-ctk", "q4_0"),
        ("--cache-type-v=q4_0",),
        ("-m", "/tmp/other.gguf"),
        ("-c", "4096"),
        ("--host", "127.0.0.1"),
        ("--port=9000",),
        ("--no-cache-prompt=1",),
        ("--no-cache-prompt", "--props"),
        ("",),
    ],
)
def test_only_allow_listed_arguments_reach_the_server(box: Box, args: tuple[str, ...]) -> None:
    proc = box.run(*args)
    assert proc.returncode == 6, proc.stderr
    assert box.server_args() is None
    assert box.record_missing()


def test_extra_arguments_reach_the_server(box: Box) -> None:
    assert box.run("--no-cache-prompt").returncode == 0
    args = box.server_args()
    assert args is not None
    assert args[-1] == "--no-cache-prompt"
