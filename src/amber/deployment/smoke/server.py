"""Smoke-test llama-server control, VRAM monitor and hardware probe (DOC3 §P.3.13)."""

from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import yaml

from amber.core.contract.tasks.deployment import HardwareProfile, ModelEntry, RoleAlias, Runtime
from amber.deployment.local.serving import GENERIC_CHAT_FORMAT, HttpGetter, LlmProps, LlmServing
from amber.deployment.smoke.protocol import SmokeCandidateEntry

__all__ = [
    "ManagedLlmServer",
    "ServerController",
    "StartedServer",
    "VramMonitor",
    "compose_override_yaml",
    "parse_nvidia_smi_csv",
    "parse_prometheus_tokens_per_s",
    "probe_hardware_profile",
    "timings_tokens_per_s",
]

CommandRunner = Callable[
    [Sequence[str], Mapping[str, str] | None], subprocess.CompletedProcess[str]
]
_METRIC_PREDICTED_TPS = re.compile(
    r"^(?:llamacpp:)?predicted_tokens_seconds(?:\{[^}]*\})?\s+([0-9]+(?:\.[0-9]+)?)",
    re.MULTILINE,
)


def _default_run(
    argv: Sequence[str], env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    merged = {**os.environ, **(dict(env) if env else {})}
    return subprocess.run(
        list(argv),
        env=merged,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def parse_nvidia_smi_csv(stdout: str) -> list[tuple[int, int]]:
    """Parse `memory.used,memory.total` CSV lines (MB) into `(used_mb, total_mb)` tuples."""
    readings: list[tuple[int, int]] = []
    for raw in stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            used = int(float(parts[0]))
            total = int(float(parts[1]))
        except ValueError:
            continue
        if used >= 0 and total > 0:
            readings.append((used, total))
    return readings


def parse_prometheus_tokens_per_s(metrics_text: str) -> float | None:
    """Read llama-server predicted tokens/s from `/metrics` Prometheus exposition text."""
    match = _METRIC_PREDICTED_TPS.search(metrics_text)
    if match is None:
        return None
    try:
        value = float(match.group(1))
    except ValueError:
        return None
    return value if value >= 0.0 else None


def timings_tokens_per_s(timings: Mapping[str, Any] | None) -> float | None:
    """Read predicted tokens/s from a llama-server completion `timings` object."""
    if not timings:
        return None
    tps = timings.get("predicted_per_second")
    if isinstance(tps, (int, float)) and not isinstance(tps, bool) and tps >= 0:
        return float(tps)
    pred_n = timings.get("predicted_n")
    pred_ms = timings.get("predicted_ms")
    if (
        isinstance(pred_n, (int, float))
        and not isinstance(pred_n, bool)
        and isinstance(pred_ms, (int, float))
        and not isinstance(pred_ms, bool)
        and pred_ms > 0
    ):
        return float(pred_n) / (float(pred_ms) / 1000.0)
    return None


class VramMonitor:
    """Samples `nvidia-smi` memory usage in a daemon thread to capture peak VRAM in MB."""

    def __init__(
        self,
        *,
        sample_fn: Callable[[], list[tuple[int, int]]] | None = None,
        interval_s: float = 1.0,
    ) -> None:
        self._sample_fn = sample_fn or self._nvidia_sample
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._peak_mb: int = 0
        self._total_mb: int = 0

    @staticmethod
    def _nvidia_sample() -> list[tuple[int, int]]:
        if shutil.which("nvidia-smi") is None:
            return []
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if proc.returncode != 0:
            return []
        return parse_nvidia_smi_csv(proc.stdout)

    def sample_once(self) -> None:
        readings = self._sample_fn()
        if not readings:
            return
        max_used = max(used for used, _ in readings)
        max_total = max(total for _, total in readings)
        with self._lock:
            self._peak_mb = max(self._peak_mb, max_used)
            self._total_mb = max(self._total_mb, max_total)

    def start(self) -> None:
        self.sample_once()
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="smoke-vram", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self._interval_s):
            self.sample_once()

    def stop(self) -> tuple[int, int]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self._interval_s + 1.0)
            self._thread = None
        with self._lock:
            return self._peak_mb, self._total_mb

    @property
    def peak_mb(self) -> int:
        with self._lock:
            return self._peak_mb


def compose_override_yaml(
    candidate: SmokeCandidateEntry,
    ctx_tokens: int,
    *,
    amber_home: str,
    server_image_digest: str | None = None,
) -> str:
    """Build a compose override for `deploy/private.yml` llm service (no `-hf`, offline)."""
    if candidate.is_placeholder:
        raise ValueError(f"cannot generate smoke compose override for placeholder {candidate.id}")
    if ctx_tokens <= 0:
        raise ValueError("ctx_tokens must be positive")
    command = [
        "--host",
        "0.0.0.0",
        "--port",
        "8080",
        "-m",
        f"/models/{candidate.file}",
        "-c",
        str(ctx_tokens),
        "-ngl",
        "all",
        "--parallel",
        "1",
        "-ctk",
        "q8_0",
        "-ctv",
        "q8_0",
        "--flash-attn",
        "auto",
        "--jinja",
        "--metrics",
        "--offline",
        "--reasoning-format",
        "auto",
        "--no-ui",
    ]
    if candidate.is_stretch:
        command.append("--cpu-moe")
    llm_service: dict[str, Any] = {
        "environment": {
            "MODEL_FILE": candidate.file,
            "MODEL_SHA256": candidate.sha256 or "",
            "CTX_TOKENS": str(ctx_tokens),
        },
        "volumes": [
            f"{amber_home}/weights:/models:ro",
            f"{amber_home}/probes:/run/probes",
        ],
        "command": command,
    }
    if server_image_digest:
        llm_service["image"] = server_image_digest
    return yaml.safe_dump({"services": {"llm": llm_service}}, sort_keys=False)


def probe_hardware_profile(
    *,
    runtime: Runtime = "docker_linux_nvidia_ctk",
    run_cmd: CommandRunner = _default_run,
) -> HardwareProfile:
    """Collect local GPU, CPU, OS and RAM facts as a `HardwareProfile`."""
    gpu_name: str | None = None
    vram_total_mb: int | None = None
    driver_version: str | None = None
    cuda_version: str | None = None

    if shutil.which("nvidia-smi") is not None or run_cmd is not _default_run:
        proc = run_cmd(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,driver_version",
                "--format=csv,noheader,nounits",
            ],
            None,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            first = proc.stdout.splitlines()[0]
            parts = [p.strip() for p in first.split(",")]
            if len(parts) >= 3:
                gpu_name = parts[0] or None
                try:
                    vram_total_mb = int(float(parts[1]))
                except ValueError:
                    vram_total_mb = None
                driver_version = parts[2] or None

    sys_name = platform.system() or "unknown"
    os_build = platform.release() or None
    cpu = platform.processor() or platform.machine() or "unknown"
    ram_gb = 0
    if (
        hasattr(os, "sysconf")
        and "SC_PAGE_SIZE" in os.sysconf_names
        and "SC_PHYS_PAGES" in os.sysconf_names
    ):
        page_sz = os.sysconf("SC_PAGE_SIZE")
        pages = os.sysconf("SC_PHYS_PAGES")
        if page_sz > 0 and pages > 0:
            ram_gb = max(1, round((page_sz * pages) / (1024**3)))

    raw_id = f"{sys_name}|{os_build}|{gpu_name}|{vram_total_mb}|{cpu}|{ram_gb}|{runtime}"
    hw_id = "hw-" + hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:12]
    return HardwareProfile(
        hw_id=hw_id,
        os=sys_name,
        os_build=os_build,
        gpu_name=gpu_name,
        vram_total_mb=vram_total_mb,
        driver_version=driver_version,
        cuda_version=cuda_version,
        cpu=cpu,
        ram_gb=ram_gb,
        runtime=runtime,
    )


@dataclass(frozen=True)
class StartedServer:
    candidate_id: str
    ctx_tokens: int
    base_url: str
    props: LlmProps
    json_action_only: bool
    vram_peak_mb: int | None
    server_digest: str


class ServerController(Protocol):
    async def start(self, candidate: SmokeCandidateEntry, ctx_tokens: int) -> StartedServer: ...

    async def stop(self) -> None: ...

    async def read_metrics_tokens_per_s(self) -> float | None: ...


class ManagedLlmServer:
    """Compose-based lifecycle around `deploy/private.yml` + `LlmServing`."""

    def __init__(
        self,
        *,
        base_url: str,
        http_client: HttpGetter,
        compose_file: str,
        env_file: str,
        amber_home: str,
        override_dir: str,
        server_image_digest: str,
        run_cmd: CommandRunner = _default_run,
        ready_timeout_s: float = 120.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = http_client
        self._serving = LlmServing(base_url, http_client)
        self._compose_file = compose_file
        self._env_file = env_file
        self._amber_home = amber_home
        self._override_dir = override_dir
        self._server_digest = server_image_digest
        self._run = run_cmd
        self._ready_timeout_s = ready_timeout_s
        self._override_path: str | None = None
        self._monitor: VramMonitor | None = None

    async def start(self, candidate: SmokeCandidateEntry, ctx_tokens: int) -> StartedServer:
        from pathlib import Path

        override_text = compose_override_yaml(
            candidate,
            ctx_tokens,
            amber_home=self._amber_home,
            server_image_digest=self._server_digest,
        )
        out_dir = Path(self._override_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        override_path = out_dir / f"smoke_{candidate.id}_{ctx_tokens}.yml"
        override_path.write_text(override_text, encoding="utf-8")
        self._override_path = str(override_path)

        monitor = VramMonitor()
        monitor.start()
        self._monitor = monitor
        proc = self._run(
            [
                "docker",
                "compose",
                "-f",
                self._compose_file,
                "-f",
                str(override_path),
                "--env-file",
                self._env_file,
                "up",
                "-d",
                "--wait",
                "llm",
            ],
            None,
        )
        if proc.returncode != 0:
            monitor.stop()
            raise RuntimeError(f"docker compose up llm failed: {proc.stderr.strip()}")
        await self._serving.wait_ready(self._ready_timeout_s)
        props = await self._serving.props()
        peak_mb, _ = monitor.stop()
        json_action_only = props.chat_format == GENERIC_CHAT_FORMAT
        return StartedServer(
            candidate_id=candidate.id,
            ctx_tokens=props.ctx_tokens,
            base_url=self._base_url,
            props=props,
            json_action_only=json_action_only,
            vram_peak_mb=peak_mb or None,
            server_digest=self._server_digest,
        )

    async def stop(self) -> None:
        if self._monitor is not None:
            self._monitor.stop()
            self._monitor = None
        if self._override_path is None:
            return
        self._run(
            [
                "docker",
                "compose",
                "-f",
                self._compose_file,
                "-f",
                self._override_path,
                "--env-file",
                self._env_file,
                "stop",
                "llm",
            ],
            None,
        )

    async def read_metrics_tokens_per_s(self) -> float | None:
        root = self._base_url.removesuffix("/v1")
        resp = await self._client.get(f"{root}/metrics")
        if resp.status_code != 200:
            return None
        text_attr = getattr(resp, "text", None)
        if isinstance(text_attr, str):
            return parse_prometheus_tokens_per_s(text_attr)
        data: object = resp.json()
        return parse_prometheus_tokens_per_s(str(data)) if data is not None else None


def model_entry_for_candidate(
    candidate: SmokeCandidateEntry,
    *,
    ctx_tokens: int,
    base_url: str,
    server_version: str | None = None,
) -> ModelEntry:
    """Build an internal `ModelEntry` view representing one smoke candidate on `llama-server`."""
    return ModelEntry(
        alias=RoleAlias.MID,
        location="LOCAL",
        provider="llamacpp",
        base_url=base_url,
        api_key_env=None,
        model_id=candidate.id,
        family=candidate.family,
        weights_sha256=candidate.sha256,
        file_name=candidate.file,
        quant=candidate.quant,
        ctx_tokens=ctx_tokens,
        server_version=server_version,
        licence=candidate.licence,
        decision_ref="smoke-eval",
        basis="DOC3 §P.3.13 smoke candidate",
    )
