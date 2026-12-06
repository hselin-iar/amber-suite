"""deploy/weights/fetch_weights.py, deploy/host/build_manifest.py and private-build.sh
(DOC3-private_deployment §P.3.10 private-build). A fake `huggingface_hub` package on PYTHONPATH
stands in for the download; the fake host (`host_fakes`) stands in for docker. Nothing is
downloaded and nothing is written inside the repository."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.integration.deployment.host_fakes import DEPLOY, REPO_ROOT, Host

FETCH = DEPLOY / "weights" / "fetch_weights.py"
MANIFEST = DEPLOY / "host" / "build_manifest.py"
BUILD = DEPLOY / "host" / "private-build.sh"
REVISION = "0123456789abcdef0123456789abcdef01234567"
BLOB = b"synthetic gguf bytes"
BLOB_SHA = hashlib.sha256(BLOB).hexdigest()
FAKE_HF = """
import json, os
from pathlib import Path

def hf_hub_download(*, repo_id, filename, revision, local_dir):
    with open(os.environ["FAKE_HF_LOG"], "a") as fh:
        fh.write(json.dumps([repo_id, filename, revision, local_dir]) + "\\n")
    if os.environ.get("FAKE_HF_FAIL"):
        raise OSError("connection reset")
    path = Path(local_dir) / filename
    path.write_bytes(os.environ.get("FAKE_HF_BYTES", "synthetic gguf bytes").encode())
    return str(path)
"""
ENTRY: dict[str, Any] = {
    "id": "syn-small",
    "repo": "synthetic-org/syn-model-GGUF",
    "file": "syn-model-q4_k_m.gguf",
    "revision": REVISION,
    "licence": "apache-2.0",
}


class Box:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        fake = tmp / "fakepkgs" / "huggingface_hub"
        fake.mkdir(parents=True)
        (fake / "__init__.py").write_text(FAKE_HF)
        self.pkgs = fake.parent
        self.log = tmp / "hf.log"
        self.home = tmp / "amber_home"
        self.home.mkdir()
        self.env_file = tmp / "deploy.env"
        self.env_file.write_text(
            "# keep me\nAMBER_HOME=/x\nMODEL_FILE=<file name>\nCTX_TOKENS=8192\n"
        )
        self.env_file.chmod(0o600)
        self.candidates = tmp / "smoke_candidates.yaml"
        self.set_entry(ENTRY)

    def set_entry(self, entry: dict[str, Any]) -> None:
        self.candidates.write_text(yaml.safe_dump({"candidates": [entry]}))

    def run(self, *args: str, hf: bool = True, **env: str) -> subprocess.CompletedProcess[str]:
        base = {"PATH": "/usr/bin:/bin", "FAKE_HF_LOG": str(self.log), "HOME": str(self.tmp)}
        if hf:
            base["PYTHONPATH"] = str(self.pkgs)
        return subprocess.run(
            [sys.executable, str(FETCH), *args],
            env={**base, **env},
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def fetch(self) -> subprocess.CompletedProcess[str]:
        return self.run(
            "fetch",
            "--candidates",
            str(self.candidates),
            "--candidate",
            "syn-small",
            "--amber-home",
            str(self.home),
            "--env-file",
            str(self.env_file),
        )

    def downloads(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [json.loads(ln) for ln in self.log.read_text().splitlines()]


@pytest.fixture
def box(tmp_path: Path) -> Box:
    return Box(tmp_path)


def test_fetch_downloads_the_pinned_file_and_writes_env(box: Box) -> None:
    proc = box.fetch()
    assert proc.returncode == 0, proc.stderr
    [(repo, file, revision, into)] = box.downloads()
    assert (repo, file, revision) == (ENTRY["repo"], ENTRY["file"], REVISION)
    assert Path(into).parent == box.home / "weights"  # temp dir beside the target
    weights = box.home / "weights" / ENTRY["file"]
    assert weights.read_bytes() == BLOB
    assert sorted(p.name for p in weights.parent.iterdir()) == [ENTRY["file"]]
    lines = box.env_file.read_text().splitlines()
    assert lines == [
        "# keep me",
        "AMBER_HOME=/x",
        f"MODEL_FILE={ENTRY['file']}",
        "CTX_TOKENS=8192",
        f"MODEL_SHA256={BLOB_SHA}",
        f"MODEL_REPO={ENTRY['repo']}",
        f"MODEL_REVISION={REVISION}",
    ]
    assert box.env_file.stat().st_mode & 0o777 == 0o600


def test_fetch_accepts_a_matching_pinned_sha(box: Box) -> None:
    box.set_entry({**ENTRY, "sha256": f"sha256:{BLOB_SHA.upper()}"})
    assert box.fetch().returncode == 0


def test_fetch_refuses_a_hash_mismatch_and_keeps_nothing(box: Box) -> None:
    box.set_entry({**ENTRY, "sha256": "b" * 64})
    before = box.env_file.read_text()
    proc = box.fetch()
    assert proc.returncode == 1
    assert "sha256" in proc.stderr
    assert list((box.home / "weights").iterdir()) == []
    assert box.env_file.read_text() == before


@pytest.mark.parametrize("revision", ["main", "v1.0", "refs/pr/3", REVISION[:12], REVISION.upper()])
def test_fetch_refuses_a_moving_revision(box: Box, revision: str) -> None:
    box.set_entry({**ENTRY, "revision": revision})
    proc = box.fetch()
    assert proc.returncode == 1
    assert "commit id" in proc.stderr
    assert box.downloads() == []


@pytest.mark.parametrize(
    "change",
    [
        {"repo": "<set by smoke decision>"},
        {"file": "<set>"},
        {"licence": "TBD"},
        {"licence": "no_public_default: from card"},
        {"basis": "no_public_default"},
        {"sha256": "<set>"},
        {"revision": ""},
        {"repo": "no-slash"},
        {"file": "../escape.gguf"},
    ],
)
def test_fetch_refuses_placeholders_and_unpinned_values(box: Box, change: dict[str, str]) -> None:
    box.set_entry({**ENTRY, **change})
    assert box.fetch().returncode == 1
    assert box.downloads() == []


def test_fetch_refuses_weights_inside_the_repository(box: Box) -> None:
    proc = box.run(
        "fetch",
        "--candidates",
        str(box.candidates),
        "--candidate",
        "syn-small",
        "--amber-home",
        str(REPO_ROOT / "data"),
        "--env-file",
        str(box.env_file),
    )
    assert proc.returncode == 1
    assert "inside the repository" in proc.stderr
    assert not (REPO_ROOT / "data" / "weights").exists()
    assert box.downloads() == []


@pytest.mark.parametrize(
    ("case", "code"),
    [("no_file", 2), ("no_entry", 2), ("no_hf", 2), ("download_error", 2), ("relative_home", 2)],
)
def test_fetch_could_not_run(box: Box, case: str, code: int) -> None:
    if case == "no_file":
        box.candidates.unlink()
    if case == "no_entry":
        box.set_entry({**ENTRY, "id": "other"})
    home = "relative/home" if case == "relative_home" else str(box.home)
    proc = box.run(
        "fetch",
        "--candidates",
        str(box.candidates),
        "--candidate",
        "syn-small",
        "--amber-home",
        home,
        "--env-file",
        str(box.env_file),
        hf=case != "no_hf",
        **({"FAKE_HF_FAIL": "1"} if case == "download_error" else {}),
    )
    assert proc.returncode == code, proc.stderr
    assert not (box.home / "weights" / ENTRY["file"]).exists()


def test_verify(box: Box) -> None:
    blob = box.tmp / "model.gguf"
    blob.write_bytes(BLOB)
    assert box.run("verify", "--file", str(blob), "--sha256", f"sha256:{BLOB_SHA}").returncode == 0
    assert box.run("verify", "--file", str(blob), "--sha256", "c" * 64).returncode == 1
    assert box.run("verify", "--file", str(box.tmp / "gone"), "--sha256", BLOB_SHA).returncode == 2
    assert box.run("verify", "--file", str(blob), "--sha256", "short").returncode == 2
    assert box.run("bogus").returncode == 2


# --- build manifest and make private-build ---------------------------------------------------

RELAY_IMAGE = "python:3.12-slim@sha256:" + "d" * 64
COMPOSE_CONFIG: dict[str, Any] = {
    "name": "amber-private",
    "services": {
        "api": {"build": {"context": "."}},
        "llm": {"build": {"context": "."}},
        "relay": {"image": RELAY_IMAGE},
    },
}


def _host(tmp: Path, box: Box) -> Host:
    host = Host(tmp / "h", "Linux")
    (host.dir / "config.json").write_text(json.dumps(COMPOSE_CONFIG))
    host.env_file.write_text(
        box.env_file.read_text().replace("AMBER_HOME=/x", f"AMBER_HOME={box.home}")
    )
    return host


def test_private_build_fetches_builds_and_records_the_manifest(tmp_path: Path, box: Box) -> None:
    host = _host(tmp_path, box)
    out = tmp_path / "reports" / "build_manifest.json"
    proc = host.run(
        BUILD,
        CANDIDATE="syn-small",
        CANDIDATES_FILE=str(box.candidates),
        AMBER_FETCH_PYTHON=sys.executable,
        AMBER_PYTHON=sys.executable,
        AMBER_BUILD_MANIFEST=str(out),
        PYTHONPATH=str(box.pkgs),
        FAKE_HF_LOG=str(box.log),
    )
    assert proc.returncode == 0, proc.stderr
    docker = host.calls("docker")
    build = next(i for i, c in enumerate(docker) if c.endswith(" build"))
    assert build < next(i for i, c in enumerate(docker) if " config --format json" in c)
    manifest = json.loads(out.read_text())
    assert manifest["schema"] == 1
    assert manifest["compose_files"] == ["deploy/private.yml"]
    assert manifest["weights"] == {
        "file": ENTRY["file"],
        "sha256": BLOB_SHA,
        "repo": ENTRY["repo"],
        "revision": REVISION,
    }
    assert sorted(manifest["images"]) == ["api", "llm", "relay"]
    assert manifest["images"]["api"]["image"] == "amber-private-api"
    assert manifest["images"]["relay"]["image"] == RELAY_IMAGE
    for img in manifest["images"].values():
        assert img["id"].startswith("sha256:")
        assert len(img["id"]) == 71


def test_private_build_stops_when_fetch_refuses(tmp_path: Path, box: Box) -> None:
    box.set_entry({**ENTRY, "revision": "main"})
    host = _host(tmp_path, box)
    out = tmp_path / "reports" / "build_manifest.json"
    proc = host.run(
        BUILD,
        CANDIDATE="syn-small",
        CANDIDATES_FILE=str(box.candidates),
        AMBER_FETCH_PYTHON=sys.executable,
        AMBER_BUILD_MANIFEST=str(out),
        PYTHONPATH=str(box.pkgs),
        FAKE_HF_LOG=str(box.log),
    )
    assert proc.returncode == 1
    assert host.calls("docker") == []
    assert not out.exists()


def test_private_build_needs_a_candidate(tmp_path: Path, box: Box) -> None:
    host = _host(tmp_path, box)
    assert host.run(BUILD).returncode == 2
    assert host.calls() == []


def test_manifest_refuses_missing_weights_keys(tmp_path: Path, box: Box) -> None:
    host = _host(tmp_path, box)
    out = tmp_path / "m.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(MANIFEST),
            "--env-file",
            str(host.env_file),
            "--out",
            str(out),
            "-f",
            str(DEPLOY / "private.yml"),
        ],
        env=host.env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert proc.returncode == 2
    assert "MODEL_FILE" in proc.stderr
    assert "MODEL_REVISION" in proc.stderr
    assert not out.exists()
    assert host.calls("docker") == []
