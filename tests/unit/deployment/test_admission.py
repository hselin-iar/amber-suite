"""`admission`, the hooks' run facts and open-item delivery, and `ProbeFileWeights.verified_hash`
(DOC3-private_deployment §P.3.7; synthetic data only)."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract.envelope import Envelope, ModelRuntime
from amber.core.contract.tasks.deployment import DecisionReason, ModelEntry
from amber.deployment import admission, deployment_hooks
from amber.deployment.admission import PostureCache
from amber.deployment.config import load_private_capabilities
from tests.integration.coordinator.harness import coordinator, request, tool_of, toy
from tests.unit.deployment.dp_runtime import PROBE_SHA, Rig, build, opened_store
from tests.unit.deployment.egress_fakes import FakeClock
from tests.unit.llm.helpers import cloud, local, models_file

SHA = "sha256:" + PROBE_SHA


def _entry(alias: str, entry: dict[str, Any]) -> ModelEntry:
    return models_file({"p": {alias: entry}}).profiles["p"][alias]  # type: ignore[index]


@asynccontextmanager
async def hooked(tmp_path: Path) -> AsyncGenerator[tuple[Rig, Any]]:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        try:
            yield rig, deployment_hooks(rig.rt, store=store, requests_dir=tmp_path / "requests")
        finally:
            await rig.rt.close()


@pytest.mark.asyncio
async def test_pd20_blocks_not_validated_except_private_deployment(tmp_path: Path) -> None:
    async with hooked(tmp_path) as (rig, _):
        rt = rig.rt
        caps = load_private_capabilities(
            rt.config_root / "deployment" / "private_capabilities.yaml"
        )
        cache = PostureCache(lambda: [admission_pass()], rig.clock, 90.0)
        await cache.refresh()
        req = request(deployment_profile_id="private")
        refused = admission.admit_node(
            req, rt.profile, caps, "bid_leveling", tool_of("bid_leveling")
        )
        assert (refused.allowed, refused.rule_id, refused.reason, refused.message) == (
            False,
            "PD-20",
            DecisionReason.CAPABILITY_NOT_VALIDATED,
            "private_capability_not_validated",
        )
        own = ("private_deployment", "deployment.check_profile")
        assert admission.admit_node(req, rt.profile, caps, *own).allowed
        rig.clock.advance(91)  # the exemption is from PD-20 only
        assert admission.admit_run(req, rt.profile, cache, caps).rule_id == "PD-15"


def admission_pass() -> Any:
    from amber.deployment.models import PostureResult

    return PostureResult(
        check_id="RT-01", result="pass", detail="ok", source_kind="profile", source_text="x"
    )


@pytest.mark.asyncio
async def test_a_failing_posture_refresh_leaves_no_results() -> None:
    calls: list[int] = []

    def check() -> list[Any]:
        calls.append(1)
        if len(calls) > 1:
            raise OSError("synthetic")
        return [admission_pass()]

    cache = PostureCache(check, FakeClock(), 90.0)
    assert cache.results() is None
    await cache.refresh()
    assert cache.results() is not None
    with pytest.raises(OSError, match="synthetic"):
        await cache.refresh()
    assert cache.results() is None


@pytest.mark.asyncio
async def test_default_posture_cache_runs_the_runtime_checks(tmp_path: Path) -> None:
    async with hooked(tmp_path) as (_, hooks):
        await hooks.refresh_posture()
        results = hooks.posture.results()
        assert results is not None
        assert len(results) == 12


@pytest.mark.asyncio
async def test_pd19_model_claims(tmp_path: Path) -> None:
    from amber.deployment.specialist import MODEL_RUNTIME

    coord, _ = coordinator(toy("bid_leveling"))
    env = await coord.run(
        request(), access=_operator(), specialist="bid_leveling", tool=tool_of("bid_leveling")
    )
    async with hooked(tmp_path) as (rig, _):
        profile = rig.rt.profile
        small = next(e for e in profile.file.model_registry if e.alias == "small")
        claim = ModelRuntime(
            location="LOCAL", provider=small.provider, model=small.model_id, version=None
        )

        def reasons(runtime: ModelRuntime | None, **run: Any) -> list[str]:
            facts = {"profile_hash": profile.hash, "weights_sha256": SHA, "egress_log_ref": "r"}
            changed = env.model_copy(
                update={
                    "model_runtime": runtime,
                    "run": env.run.model_copy(update=facts | run),
                }
            )
            verdict = admission.guard_envelope(changed, profile, rig.rt.scanner, home_scope="P-1")
            return [detail for _, detail in verdict.findings]

        assert reasons(claim) == []
        # no model claimed (blocked envelopes and the code-only deployment tools)
        none: dict[str, Any] = {"weights_sha256": None, "egress_log_ref": None}
        assert reasons(None, **none) == []
        assert reasons(MODEL_RUNTIME, **none) == []
        assert reasons(claim, weights_sha256=None) == ["weights_hash_mismatch"]
        assert reasons(claim, weights_sha256="sha256:" + "1" * 64) == ["weights_hash_mismatch"]
        assert reasons(claim, egress_log_ref=None) == ["egress_log_ref_missing"]
        assert reasons(claim.model_copy(update={"model": "other"})) == ["model_not_registered"]
        assert reasons(claim.model_copy(update={"location": "CLOUD"})) == ["model_not_local"]


@pytest.mark.asyncio
async def test_price_view_is_narrowed_for_deployment_only(tmp_path: Path) -> None:
    from amber.core.contract.envelope import Access

    access = Access(roles=["operator"], price_view=True)
    async with hooked(tmp_path) as (_, hooks):
        assert hooks.narrow_access("private_deployment", access).price_view is False
        assert hooks.narrow_access("bid_leveling", access) == access


@pytest.mark.asyncio
async def test_run_facts(tmp_path: Path) -> None:
    async with hooked(tmp_path) as (rig, hooks):
        rt = rig.rt
        empty = hooks.run_facts(["RUN-A", "RUN-B"])
        assert (empty.egress_log_ref, empty.weights_sha256, empty.model_runtime) == (
            None,
            None,
            None,
        )
        small = _entry("small", local("small", model_id="m-small"))
        rt.emitter._seqs.update({"RUN-A": (7, 9), "RUN-B": (3, 4)})  # pyright: ignore[reportPrivateUsage]
        rt.record_model_use("RUN-A", small)
        facts = hooks.run_facts(["RUN-A", "RUN-B"])
        assert facts.egress_log_ref == "egresslog:3-9"
        assert facts.weights_sha256 == SHA
        assert facts.model_runtime is not None
        assert (facts.model_runtime.location, facts.model_runtime.model) == ("LOCAL", "m-small")
        # one LOCAL model without a verified hash: no hash at all
        rt.record_model_use("RUN-B", _entry("mid", local("mid", model_id="m-mid")))
        assert hooks.run_facts(["RUN-A", "RUN-B"]).weights_sha256 is None
        # any CLOUD model shows as CLOUD
        rt.record_model_use("RUN-B", _entry("strong", cloud("strong")))
        shown = hooks.run_facts(["RUN-A", "RUN-B"]).model_runtime
        assert shown is not None
        assert shown.location == "CLOUD"
        # facts survive the end of the run, and the hash is the one seen at use time
        rt.runs.start("RUN-A", "P-1")
        await hooks.run_ended("RUN-A")
        (rt.probe_dir / "llm.json").unlink()
        assert hooks.run_facts(["RUN-A"]) == facts.__class__(
            egress_log_ref="egresslog:7-9",
            weights_sha256=SHA,
            model_runtime=facts.model_runtime,
        )


@pytest.mark.asyncio
async def test_verified_hash_is_the_probe_hash_or_none(tmp_path: Path) -> None:
    async with hooked(tmp_path) as (rig, _):
        weights = rig.rt.weights
        assert weights.verified_hash("small") == SHA
        assert weights.verified_hash("mid") is None
        assert weights.verified_hash("nope") is None
        rig.clock.advance(181)
        assert weights.verified_hash("small") is None


@pytest.mark.asyncio
async def test_open_items_reach_the_envelope_of_the_run_that_caused_them(tmp_path: Path) -> None:
    from amber.core.contract.tasks.deployment import Classification

    coord, _ = coordinator(toy("bid_leveling"))
    env: Envelope = await coord.run(
        request(), access=_operator(), specialist="bid_leveling", tool=tool_of("bid_leveling")
    )
    async with hooked(tmp_path) as (rig, hooks):
        rt = rig.rt
        view = rt.profile.view
        env = env.model_copy(update={"run": env.run.model_copy(update={"profile_hash": view.hash})})
        cls = Classification(
            data_class="internal", policy_class="unclassified", unclassified_paths=["item.new"]
        )
        rt.guard._raise_open_items(cls, env.run.run_id)  # pyright: ignore[reportPrivateUsage]
        rt.guard._raise_open_items(cls, "RUN-OTHER")  # pyright: ignore[reportPrivateUsage]
        out = hooks.guard_envelope(env, view)
        assert [i.needed for i in out.open_items] == ["class row for field path item.new"]
        assert out.status == "needs_human"
        assert hooks.guard_envelope(out, view).open_items == out.open_items
        other = env.model_copy(update={"run": env.run.model_copy(update={"run_id": "RUN-NONE"})})
        clean = hooks.guard_envelope(other, view)
        assert (clean.open_items, clean.status) == ([], "complete")


def _operator() -> Any:
    from tests.integration.coordinator.harness import OPERATOR

    return OPERATOR
