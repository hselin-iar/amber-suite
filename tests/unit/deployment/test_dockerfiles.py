"""Static checks of deploy/images/Dockerfile.* (DOC3-private_deployment §P.3.10-§P.3.11; 12c).

Images are built only on a connected host; these tests read the Dockerfiles as text: pinned
bases, a final llm stage with no download tool, compiler or package manager (E2), the API
command, runtime-only Python groups, offline env, non-root users, and COPY sources that exist."""

from __future__ import annotations

import fnmatch
import json
import re
import shlex
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from tests.unit.deployment.dp_helpers import REPO_ROOT

IMAGES = REPO_ROOT / "deploy" / "images"
NAMES = ("llm", "api", "ui", "checker")
SHA40 = re.compile(r"^[0-9a-f]{40}$")


@dataclass
class Stage:
    base: str
    name: str | None
    lines: list[str] = field(default_factory=lambda: [])

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def _instructions(path: Path) -> list[str]:
    """Logical instructions: continuation lines joined, comments and blank lines dropped.
    Heredoc bodies (RUN <<'PY' ... PY) stay attached to their RUN."""
    out: list[str] = []
    buf = ""
    heredoc: str | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        if heredoc is not None:
            out[-1] += "\n" + raw
            if raw.strip() == heredoc:
                heredoc = None
            continue
        line = raw.strip()
        if not buf and (not line or line.startswith("#")):
            continue
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        full = buf + line
        buf = ""
        out.append(full)
        m = re.search(r"<<-?'?(\w+)'?\s*$", full)
        if m and full.split(None, 1)[0].upper() == "RUN":
            heredoc = m.group(1)
    return out


def _stages(name: str) -> list[Stage]:
    stages: list[Stage] = []
    for ins in _instructions(IMAGES / f"Dockerfile.{name}"):
        if ins.upper().startswith("FROM "):
            parts = ins.split()
            stages.append(Stage(parts[1], parts[3] if len(parts) > 3 else None))
        else:
            assert stages, f"instruction before FROM in Dockerfile.{name}: {ins}"
            stages[-1].lines.append(ins)
    return stages


def _final(name: str) -> Stage:
    return _stages(name)[-1]


def _exec_form(stage: Stage, keyword: str) -> list[str]:
    found = [ln for ln in stage.lines if ln.upper().startswith(keyword + " ")]
    assert found, f"no {keyword}"
    value: object = json.loads(found[-1].split(None, 1)[1])
    assert isinstance(value, list)
    return [str(v) for v in cast(list[object], value)]


@pytest.mark.parametrize("name", NAMES)
def test_every_base_image_is_pinned_by_tag_and_digest(name: str) -> None:
    for stage in _stages(name):
        assert re.fullmatch(r"[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}", stage.base), stage.base
        tag = stage.base.split("@")[0].rsplit(":", 1)[1]
        assert tag != "latest"
        assert re.search(r"\d", tag), f"tag {tag} carries no version"


@pytest.mark.parametrize("name", NAMES)
def test_final_stage_runs_as_a_non_root_user(name: str) -> None:
    users = [ln.split(None, 1)[1] for ln in _final(name).lines if ln.upper().startswith("USER ")]
    assert users, name
    assert users[-1].split(":")[0] not in {"root", "0"}


def _ignored(path: str, patterns: list[str]) -> bool:
    """Docker's rule: the last pattern matching the path or one of its parent directories wins;
    `!` re-includes. `**/x` also matches `x` at the root."""
    parts = path.split("/")
    candidates = ["/".join(parts[: i + 1]) for i in range(len(parts))]
    ignored = False
    for raw in patterns:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        negate = line.startswith("!")
        pat = line[1:] if negate else line
        pat = pat.strip("/")
        pats = [pat, pat[3:]] if pat.startswith("**/") else [pat]
        if any(fnmatch.fnmatchcase(c, p) for c in candidates for p in pats):
            ignored = not negate
    return ignored


@pytest.mark.parametrize("name", NAMES)
def test_copy_sources_exist_and_dockerignore_lets_them_through(name: str) -> None:
    ignore = (IMAGES / f"Dockerfile.{name}.dockerignore").read_text(encoding="utf-8").splitlines()
    assert "*" in ignore, "context is the repo root: deny everything, then allow"
    for stage in _stages(name):
        for ln in stage.lines:
            if not ln.upper().startswith("COPY ") or "--from=" in ln:
                continue
            words = [w for w in shlex.split(ln)[1:] if not w.startswith("--")]
            for src in words[:-1]:
                path = src.rstrip("/")
                assert (REPO_ROOT / path).exists(), f"COPY source {src} missing"
                assert not _ignored(path + ("/x" if path == src[:-1] else ""), ignore), (
                    f"{src} is excluded by Dockerfile.{name}.dockerignore"
                )


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "deploy/.env",
        "ui/.env",
        "ui/.env.local",
        "ui/src/.env.production",
        "src/amber/.env",
        "deploy/images/.env.build",
    ],
)
def test_dockerignore_never_sends_env_files(name: str, path: str) -> None:
    ignore = (IMAGES / f"Dockerfile.{name}.dockerignore").read_text(encoding="utf-8").splitlines()
    assert _ignored(path, ignore), f"{path} reaches the Dockerfile.{name} build context"


def test_llm_builds_pinned_llama_cpp_with_cuda_and_llguidance() -> None:
    build = _stages("llm")[0].text
    tag = re.search(r"ARG LLAMA_CPP_TAG=(b\d+)", build)
    commit = re.search(r"ARG LLAMA_CPP_COMMIT=(\S+)", build)
    assert tag
    assert commit
    assert SHA40.match(commit.group(1))
    assert '--branch "${LLAMA_CPP_TAG}"' in build
    assert 'rev-parse HEAD)" = "${LLAMA_CPP_COMMIT}"' in build
    for flag in (
        "-DGGML_CUDA=ON",
        "-DLLAMA_LLGUIDANCE=ON",
        "-DGGML_NATIVE=OFF",
        "-DLLAMA_USE_PREBUILT_UI=OFF",
        "--target llama-server",
    ):
        assert flag in build, flag
    assert "sha256sum -c" in build  # rustup-init is checked before it runs
    assert "devel" in _stages("llm")[0].base
    assert "runtime" in _final("llm").base


def test_llm_final_stage_has_no_downloader_compiler_or_package_manager() -> None:
    final = _final("llm")
    text = final.text
    for word in (
        "curl",
        "wget",
        "apt-get install",
        "apt install",
        "cargo",
        "rustup",
        "cmake",
        "gcc",
        "build-essential",
        "pip install",
    ):
        assert word not in text, word
    assert "rm -rf /usr/bin/apt* /usr/bin/dpkg*" in text
    copies = [ln for ln in final.lines if ln.upper().startswith("COPY ")]
    assert any("--from=build" in c and "llama-server" in c for c in copies)
    assert _exec_form(final, "ENTRYPOINT") == ["/usr/local/bin/llm-entrypoint.sh"]
    assert any("llm-entrypoint.sh" in c and "probe.sh" in c for c in copies)


def test_api_runs_the_serve_module() -> None:
    assert _exec_form(_final("api"), "CMD") == ["python", "-m", "amber.deployment.serve"]


def test_api_installs_runtime_groups_only() -> None:
    build = _stages("api")[1].text
    syncs = re.findall(r"uv sync[^\n&]*", build)
    assert len(syncs) == 2
    for sync in syncs:
        assert "--frozen" in sync
        assert "--no-default-groups" in sync
        assert "--group" not in sync
        assert "--all-groups" not in sync
        assert "--extra" not in sync
    assert "--no-editable" in syncs[-1]


def test_api_image_carries_tesseract_and_a_headless_jre_with_offline_java_options() -> None:
    final = _final("api").text
    assert "tesseract-ocr" in final
    assert re.search(r"openjdk-\d+-jre-headless", final)
    opts = re.search(r'JAVA_TOOL_OPTIONS="([^"]+)"', final)
    assert opts
    assert "-Djava.awt.headless=true" in opts.group(1)
    assert "-Djava.net.useSystemProxies=false" in opts.group(1)


def test_api_mpxj_block_is_marked_and_pinned() -> None:
    text = (IMAGES / "Dockerfile.api").read_text(encoding="utf-8")
    block = text.split("# --- MPXJ block", 1)[1].split("# --- end MPXJ block", 1)[0]
    assert re.search(r"ARG MPXJ_VERSION=\d+\.\d+\.\d+", block)
    assert re.search(r"ARG JPYPE1_VERSION=\d+\.\d+\.\d+", block)
    assert '"mpxj==${MPXJ_VERSION}"' in block
    assert '"jpype1==${JPYPE1_VERSION}"' in block
    # The image pins are the versions that ship. A project dependency on either package (the
    # schedule_risk runtime needs both in process) must admit the pinned version.
    declared = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    requirements = [Requirement(dep) for dep in declared["project"]["dependencies"]]
    for package, arg in (("mpxj", "MPXJ_VERSION"), ("jpype1", "JPYPE1_VERSION")):
        match = re.search(rf"ARG {arg}=(\S+)", block)
        assert match
        for requirement in requirements:
            if canonicalize_name(requirement.name) == package:
                assert requirement.specifier.contains(match.group(1)), (package, requirement)
    assert "openjdk" not in "\n".join(s.text for s in _stages("llm") + _stages("checker"))


def test_ui_listens_on_all_container_interfaces_without_telemetry() -> None:
    final = _final("ui")
    cmd = _exec_form(final, "CMD")
    assert cmd[:2] == ["node_modules/.bin/next", "start"]
    assert cmd[cmd.index("--hostname") + 1] == "0.0.0.0"
    assert cmd[cmd.index("--port") + 1] == "3000"
    assert "NEXT_TELEMETRY_DISABLED=1" in final.text
    assert "NEXT_TELEMETRY_DISABLED=1" in _stages("ui")[0].text
    assert "npm ci" in _stages("ui")[0].text


def test_checker_is_offline_pinned_and_runs_the_standalone_service() -> None:
    build = _stages("checker")[0].text
    commit = re.search(r"ARG MINICHECK_COMMIT=(\S+)", build)
    revision = re.search(r"ARG MINICHECK_MODEL_REVISION=(\S+)", build)
    assert commit
    assert SHA40.match(commit.group(1))
    assert revision
    assert SHA40.match(revision.group(1))
    assert "MiniCheck.git@${MINICHECK_COMMIT}" in build
    assert "lytang/MiniCheck-Flan-T5-Large" in build
    assert "download.pytorch.org/whl/cpu" in build
    assert "Bespoke" not in build
    assert 'nltk.download("punkt_tab"' in build
    assert '"punkt"' not in build
    for pin in (
        "TORCH_VERSION",
        "TRANSFORMERS_VERSION",
        "ACCELERATE_VERSION",
        "NLTK_VERSION",
        "HUGGINGFACE_HUB_VERSION",
        "TOKENIZERS_VERSION",
        "SAFETENSORS_VERSION",
        "REGEX_VERSION",
        "REQUESTS_VERSION",
    ):
        assert re.search(rf"ARG {pin}=\d+(\.\d+)+\b", build), pin
        assert f"=${{{pin}}}" in build, pin
    final = _final("checker").text
    for env in (
        "HF_HUB_OFFLINE=1",
        "TRANSFORMERS_OFFLINE=1",
        "HF_DATASETS_OFFLINE=1",
        "HF_HUB_DISABLE_TELEMETRY=1",
        "NLTK_DATA=/models/nltk_data",
        "CHECKER_CACHE_DIR=/models/minicheck",
        "PROBE_SERVICE=checker",
    ):
        assert env in final, env
    assert "COPY src/amber/deployment/local/checker_service.py /app/checker_service.py" in final
    cmd = _exec_form(_final("checker"), "CMD")
    assert cmd[:2] == ["bash", "-c"]
    assert "probe.sh --watch-pid $$ &" in cmd[2]
    assert "exec python /app/checker_service.py --host 0.0.0.0 --port 8081" in cmd[2]


def test_checker_bakes_one_weights_hash_and_reverifies_it_at_start() -> None:
    build = _stages("checker")[0].text
    assert "COPY src/amber/deployment/local/weights_manifest.py /app/weights_manifest.py" in build
    assert "python /app/weights_manifest.py" in build
    assert "--write-manifest /models/minicheck/WEIGHTS.manifest" in build
    assert "> /models/minicheck/WEIGHTS.sha256" in build
    final = _final("checker")
    copies = [ln for ln in final.lines if ln.upper().startswith("COPY ")]
    assert any("weights_manifest.py" in c and "/app/" in c for c in copies)
    assert any("checker-entrypoint.sh" in c and "probe.sh" in c for c in copies)
    assert _exec_form(final, "ENTRYPOINT") == ["/usr/local/bin/checker-entrypoint.sh"]
    assert "USER 10001:10001" in final.text
    script = (IMAGES / "checker-entrypoint.sh").read_text(encoding="utf-8")
    assert "/app/weights_manifest.py" in script
    assert 'BAKED="$CACHE_DIR/WEIGHTS.sha256"' in script
    for var in (
        "PROBE_WEIGHTS_FILE",
        "PROBE_WEIGHTS_SHA256",
        "PROBE_WEIGHTS_SIZE",
        "PROBE_WEIGHTS_MTIME",
        "PROBE_WEIGHTS_MATCH=1",
        "PROBE_WEIGHTS_MATCH=0",
    ):
        assert var in script, var
    assert script.rstrip().endswith('exec "$@"')
