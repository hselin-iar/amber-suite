"""RT-08 GPU visible to `llm`: the `llm` probe's `gpu` list (one `{name, memory_total_mb,
driver_version}` per device, from `nvidia-smi`) has at least one device. No device or no GPU
fact is `fail` with severity blocking (DOC2 E13: CPU mode allowed but flagged; parity invalid).
probe.sh does not write `gpu` yet (12e), so the check fails closed until it does."""

from __future__ import annotations

from typing import Any, cast

from amber.deployment import ids
from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture import facts_text, not_private, private_only
from amber.deployment.posture.probes import read_probe


def _gpus(raw: object) -> list[dict[str, Any]] | None:
    if not isinstance(raw, list):
        return None
    gpus = cast("list[Any]", raw)
    ok = all(
        isinstance(g, dict)
        and isinstance(cast("dict[str, Any]", g).get("name"), str)
        and isinstance(cast("dict[str, Any]", g).get("memory_total_mb"), int)
        for g in gpus
    )
    return cast("list[dict[str, Any]]", gpus) if ok else None


def check(inputs: PostureInputs) -> PostureResult:
    if not private_only(inputs):
        return not_private(ids.RT_08, inputs, "probe")
    f = read_probe(inputs.probe_dir, "llm", now=inputs.now, max_age_s=inputs.probe_max_age_s)
    gpus = _gpus(f.data.get("gpu")) if f.fresh else None
    observed: dict[str, str | int | bool] = {"llm_probe": f.state}
    if not f.fresh:
        detail = f"llm_probe_{f.state}"
    elif gpus is None:
        detail = "gpu_fact_missing"
    elif not gpus:
        detail = "no_gpu_visible"
    else:
        detail = ""
        observed |= {
            ids.VF_GPU_NAME: str(gpus[0]["name"]),
            ids.VF_VRAM_TOTAL_MB: int(gpus[0]["memory_total_mb"]),
            "gpu_count": len(gpus),
        }
    return PostureResult(
        check_id=ids.RT_08,
        result="fail" if detail else "pass",
        detail=detail or "gpu_visible",
        source_kind="probe",
        source_text=facts_text(
            ids.RT_08,
            {"llm_probe": f.state, **{k: v for k, v in observed.items() if k != "llm_probe"}},
        ),
        observed=observed,
        fresh_until=f.fresh_until,
        stale=f.state == "stale",
    )
