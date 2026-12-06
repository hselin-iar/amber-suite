"""`admission`, the hooks' run facts and open-item delivery, and `ProbeFileWeights.verified_hash`
(DOC3-private_deployment §P.3.7; synthetic data only)."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from amber.core.contract.envelope import Envelope, ModelRuntime
from amber.core.contract.tasks.deployment import DecisionReason, ModelEntry
from amber.deployment import admission, deployment_hooks
from amber.deployment.admission import PostureCache
from amber.deployment.config import load_private_capabilities
from amber.deployment.guard.client import SYSTEM_RUN_PREFIX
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


def _validated_caps(rt: Any) -> Any:
    """The shipped capability list with one tool of `bid_leveling` validated, so PD-20 passes and
    a node's refusal can only come from PD-15."""
    caps = load_private_capabilities(rt.config_root / "deployment" / "private_capabilities.yaml")
    entry = caps.specialists["bid_leveling"]
    caps.specialists["bid_leveling"] = entry.model_copy(
        update={"tools": {tool_of("bid_leveling"): "validated"}}
    )
    return caps


@pytest.mark.asyncio
async def test_a_run_entering_through_a_private_deployment_tool_skips_only_the_pd15_run_gate(
    tmp_path: Path,
) -> None:
    async with hooked(tmp_path) as (rig, _):
        rt = rig.rt
        caps = _validated_caps(rt)
        stale = PostureCache(lambda: [admission_pass()], rig.clock, 90.0)  # never refreshed
        req = request(deployment_profile_id="private")
        own = "private_deployment"
        assert admission.admit_run(req, rt.profile, stale, caps, own).allowed
        # no entry, or any other entry, is still gated
        for entry in (None, "bid_leveling"):
            verdict = admission.admit_run(req, rt.profile, stale, caps, entry)
            assert (verdict.allowed, verdict.rule_id) == (False, "PD-15")
        # the rest of admission still refuses an exempt run
        mismatch = request(deployment_profile_id="cloud")
        refused = admission.admit_run(mismatch, rt.profile, stale, caps, own)
        assert refused.reason == DecisionReason.PROFILE_MISMATCH
        policy = request(deployment_profile_id="private", task={"allowlist": ["x"]})
        assert admission.admit_run(policy, rt.profile, stale, caps, own).rule_id == "PD-9"
        system = req.model_copy(update={"project_id": SYSTEM_RUN_PREFIX + "X"})
        assert admission.admit_run(system, rt.profile, stale, caps, own).rule_id == "PD-1"


@pytest.mark.asyncio
async def test_admit_node_applies_pd15_to_a_non_exempt_node_only_when_given_the_posture(
    tmp_path: Path,
) -> None:
    async with hooked(tmp_path) as (rig, _):
        rt = rig.rt
        caps = _validated_caps(rt)
        stale = PostureCache(lambda: [admission_pass()], rig.clock, 90.0)  # never refreshed
        req = request(deployment_profile_id="private")
        node = ("bid_leveling", tool_of("bid_leveling"))
        assert admission.admit_node(req, rt.profile, caps, *node).allowed
        gated = admission.admit_node(req, rt.profile, caps, *node, stale)
        assert (gated.allowed, gated.rule_id) == (False, "PD-15")
        exempt = ("private_deployment", "deployment.check_profile")
        assert admission.admit_node(req, rt.profile, caps, *exempt, stale).allowed
        await stale.refresh()
        assert admission.admit_node(req, rt.profile, caps, *node, stale).allowed


@pytest.mark.asyncio
async def test_hooks_gate_the_other_nodes_of_a_run_that_skipped_the_run_gate(
    tmp_path: Path,
) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        try:
            hooks = deployment_hooks(
                rig.rt,
                store=store,
                requests_dir=tmp_path / "requests",
                capabilities=_validated_caps(rig.rt),
            )
            profile = SimpleNamespace(id="private")
            req = request(deployment_profile_id="private")
            node = ("bid_leveling", tool_of("bid_leveling"))
            # the posture cache was never refreshed, so every PD-15 gate refuses
            plain = hooks.admit_run(req, profile, "RUN-PLAIN")  # type: ignore[arg-type]
            assert plain is not None
            assert "PD-15" in plain.message
            entry = hooks.admit_run(
                req,
                profile,  # type: ignore[arg-type]
                "RUN-OWN",
                entry_specialist="private_deployment",
            )
            assert entry is None
            refused = hooks.admit_node(req, profile, *node, "RUN-OWN")  # type: ignore[arg-type]
            assert refused is not None
            assert "PD-15" in refused.message
            own = ("private_deployment", "deployment.check_profile")
            assert hooks.admit_node(req, profile, *own, "RUN-OWN") is None  # type: ignore[arg-type]
            # a run that was admitted the ordinary way is not re-gated per node
            assert hooks.admit_node(req, profile, *node, "RUN-OTHER") is None  # type: ignore[arg-type]
            await hooks.run_ended("RUN-OWN")
            assert hooks.admit_node(req, profile, *node, "RUN-OWN") is None  # type: ignore[arg-type]
        finally:
            await rig.rt.close()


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
