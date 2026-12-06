"""`amber.deployment.runtime` (A12 12d-1): build, the PD-13 health poller through the guard,
the run registry and `egress.decision` adapter, bind/current, run end and close."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from amber.core.contract.decisions import HumanDecision
from amber.core.contract.events import EgressDecisionPayload
from amber.core.contract.registries import DecisionKind
from amber.core.contract.tasks.deployment import Decision, DecisionReason
from amber.core.store import DecisionRepo
from amber.core.store.scope import ScopeGuard
from amber.deployment import (
    DeploymentRuntime,
    EgressBlocked,
    bind_runtime,
    current_runtime,
)
from amber.deployment.egress_types import RunRecord
from amber.deployment.runtime import (
    DEPLOYMENT_SCOPE,
    HEALTH_RUN,
    ActiveRuns,
    CoreSubnetInvalid,
    CoreSubnetMissing,
    RunBinding,
    RunDecisionEmitter,
    StoreDecisionSource,
    health_urls,
)
from tests.unit.deployment.dp_helpers import NOW, SHA, read, write
from tests.unit.deployment.dp_runtime import build, config_root, opened_store
from tests.unit.deployment.egress_fakes import intent

NODE_RUN = "RUN-" + "A" * 26
"""A node run id has the same `RUN-<26>` shape as a root run (core/coordinator/scheduler.py)."""


class Events:
    def __init__(self) -> None:
        self.emitted: list[tuple[str, Any]] = []

    def emit(self, kind: str, payload: Any, /) -> None:
        self.emitted.append((kind, payload))


@pytest.mark.asyncio
async def test_private_runtime_fields(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        rt = rig.rt
        try:
            assert isinstance(rt, DeploymentRuntime)
            assert rt.mode == "strict"
            assert rt.profile.file.profile_id == "private"
            assert (rt.probe_dir, rt.hostfacts_dir, rt.logs_dir) == (
                tmp_path / "probes",
                tmp_path / "hostfacts",
                tmp_path / "logs",
            )
            assert rt.core_subnet == "172.30.20.0/24"
            assert rt.rulepack["posture.probe_max_age_s"] == 180
            assert health_urls(rt.profile) == {
                "llm": "http://llm:8080/health",
                "checker": "http://checker:8081/health",
            }
            assert rt.weights.verified("small")
            assert not rt.weights.verified("mid")  # zero placeholder hash never verifies
            assert rt.open_items() == ()
        finally:
            await rt.close()


@pytest.mark.asyncio
async def test_private_without_core_subnet_is_refused(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        with pytest.raises(CoreSubnetMissing):
            build(tmp_path, store, core_subnet=None)


@pytest.mark.asyncio
async def test_cloud_runtime_observes_and_needs_no_subnet(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store, kind="cloud", core_subnet=None)
        try:
            assert (rig.rt.mode, rig.rt.core_subnet) == ("observe", None)
        finally:
            await rig.rt.close()


@pytest.mark.asyncio
async def test_health_poll_is_allowed_through_the_guard_by_the_manifest(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        try:
            assert not rig.rt.health.healthy("llm")
            await rig.rt.poll_health()
            assert rig.rt.health.healthy("llm")
            assert rig.rt.health.healthy("checker")
            assert [r.url.host for r in rig.remote.requests] == ["llm", "checker"]
            rows = rig.rows()
            assert [(r["destination"], r["decision"], r["rule_id"]) for r in rows] == [
                ("local:llm", "allow", "ALLOW"),
                ("local:checker", "allow", "ALLOW"),
            ]
            assert {(r["caller"], r["run_id"], r["channel"]) for r in rows} == {
                ("deployment", HEALTH_RUN.run_id, "guarded_client")
            }
        finally:
            await rig.rt.close()


@pytest.mark.asyncio
async def test_health_poll_is_blocked_without_the_manifest_entry(tmp_path: Path) -> None:
    root = config_root(tmp_path)
    path = root / "egress_manifests" / "deployment.yaml"
    manifest = read(path)
    manifest["entries"] = [e for e in manifest["entries"] if e["destination_ref"] != "local:llm"]
    write(path, manifest)
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store, root=root)
        try:
            with pytest.raises(EgressBlocked) as info:
                await rig.rt.poll_health()
            assert info.value.decision.reason_code == "NOT_IN_MANIFEST"
            assert rig.remote.requests == []
            assert not rig.rt.health.healthy("llm")
            [row] = rig.rows()
            assert (row["destination"], row["decision"], row["rule_id"]) == (
                "local:llm",
                "block",
                "PD-2",
            )
        finally:
            await rig.rt.close()


@pytest.mark.asyncio
async def test_run_registry_accepts_node_runs_and_emits_decisions(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        rt = rig.rt
        events = Events()
        try:
            rt.runs.start(NODE_RUN, "proj-1", events=events)
            record = rt.runs.get(NODE_RUN)
            assert record is not None
            assert record.active
            context = rt.fetch_call_context(
                RunBinding(NODE_RUN, "req-1", "corr-1", "proj-1", "scope-1")
            )
            client = rt.http_client("product_discovery", "fetch.page")
            with (
                context(
                    caller="product_discovery",
                    purpose="fetch.page",
                    channel="core.fetch",
                    call_kind="fetch",
                    field_paths=(),
                ),
                pytest.raises(EgressBlocked),
            ):
                await client.get("https://maker.example/sheet")
            [(kind, payload)] = events.emitted
            assert kind == "egress.decision"
            assert isinstance(payload, EgressDecisionPayload)
            assert (payload.decision, payload.rule_id, payload.seq) == ("block", "PD-2", 1)
            [row] = rig.rows()
            assert (row["run_id"], row["request_id"], row["caller"]) == (
                NODE_RUN,
                "req-1",
                "product_discovery",
            )
            await rt.run_ended(NODE_RUN)
            assert rt.runs.get(NODE_RUN) is None  # pruned at run end
            assert rt.runs.events_for(NODE_RUN) is None
            assert rt.emitter.seq_range(NODE_RUN) == (1, 1)  # kept for run facts
        finally:
            await rt.close()


@pytest.mark.asyncio
async def test_unknown_caller_is_refused_by_the_adapter(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        try:
            with pytest.raises(ValidationError):
                rig.rt.http_client("not_a_caller", "fetch.page")
        finally:
            await rig.rt.close()


@pytest.mark.asyncio
async def test_close_flushes_to_the_store_and_is_idempotent(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        await rig.rt.poll_health()
        await rig.rt.close()
        await rig.rt.close()
        assert rig.rt.log.verify_chain(1, 2).ok


@pytest.mark.asyncio
async def test_bind_and_current_runtime(tmp_path: Path) -> None:
    bind_runtime(None)
    with pytest.raises(RuntimeError):
        current_runtime()
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        try:
            bind_runtime(rig.rt)
            assert current_runtime() is rig.rt
        finally:
            bind_runtime(None)
            await rig.rt.close()


@pytest.mark.asyncio
async def test_poller_task_polls_until_cancelled(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        task = asyncio.create_task(rig.rt.run_health_poller())
        try:
            for _ in range(100):
                if rig.rt.health.healthy("checker"):
                    break
                await asyncio.sleep(0)
            assert rig.rt.health.healthy("llm")
            assert rig.rt.health.healthy("checker")
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            task.cancel()
            await rig.rt.close()


@pytest.mark.asyncio
async def test_core_subnet_with_host_bits_is_refused_at_build(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        with pytest.raises(CoreSubnetInvalid, match=r"172\.30\.20\.1/24"):
            build(tmp_path, store, core_subnet="172.30.20.1/24")


@pytest.mark.asyncio
async def test_system_run_ids_are_registered_by_the_runtime_only(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        try:
            with pytest.raises(ValueError, match="system runs"):
                rig.rt.runs.start(HEALTH_RUN.run_id, "proj-1")
            with pytest.raises(ValueError, match="system runs"):
                rig.rt.runs.start("SYS-other", "proj-1")
            record = rig.rt.runs.get(HEALTH_RUN.run_id)
            assert record == RunRecord(HEALTH_RUN.run_id, DEPLOYMENT_SCOPE, True)
        finally:
            await rig.rt.close()


async def _call_on(rig: Any, *, caller: str, purpose: str, run: RunBinding, **req: Any) -> None:
    context = rig.rt.fetch_call_context(run)
    client = rig.rt.http_client(caller, purpose)
    with context(
        caller=caller, purpose=purpose, channel="guarded_client", call_kind="fetch", field_paths=()
    ):
        await client.request(req.get("method", "GET"), req["url"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("caller", "purpose"),
    [("product_discovery", "health.poll"), ("deployment", "fetch.page")],
)
async def test_the_health_run_cannot_be_borrowed(tmp_path: Path, caller: str, purpose: str) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        try:
            with pytest.raises(EgressBlocked) as info:
                await _call_on(
                    rig,
                    caller=caller,
                    purpose=purpose,
                    run=HEALTH_RUN,
                    url="http://llm:8080/health",
                )
            assert (info.value.decision.rule_id, info.value.decision.reason_code) == (
                "PD-1",
                "NO_CALL_CONTEXT",
            )
            assert rig.remote.requests == []
            [row] = rig.rows()
            assert (row["caller"], row["decision"], row["rule_id"]) == (caller, "block", "PD-1")
        finally:
            await rig.rt.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("POST", "http://llm:8080/health"),
        ("GET", "http://llm:8080/v1/chat/completions"),
        ("GET", "http://llm:8080/health?x=1"),
    ],
)
async def test_health_poll_is_only_a_get_to_the_health_path(
    tmp_path: Path, method: str, url: str
) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        try:
            with pytest.raises(EgressBlocked) as info:
                await _call_on(
                    rig,
                    caller="deployment",
                    purpose="health.poll",
                    run=HEALTH_RUN,
                    method=method,
                    url=url,
                )
            assert (info.value.decision.rule_id, info.value.decision.reason_code) == (
                "PD-2",
                "NOT_IN_MANIFEST",
            )
            assert rig.remote.requests == []
            [row] = rig.rows()
            assert (row["destination"], row["decision"]) == ("local:llm", "block")
        finally:
            await rig.rt.close()


def _decision(decision_id: str) -> HumanDecision:
    return HumanDecision(
        decision_id=decision_id,
        kind=DecisionKind.OPEN_ITEM_ANSWER,
        subject_ref="OI-1",
        subject_hash="h",
        decided_by="human:pm",
        decided_at=NOW,
        decision={"answer": "yes"},
        reasons=["synthetic"],
    )


@pytest.mark.asyncio
async def test_decisions_are_read_from_the_install_scope_only(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        repo = DecisionRepo(store)
        await repo.append(
            ScopeGuard(frozenset({"S-PROJECT"}), price_view=False),
            "S-PROJECT",
            _decision("HD-PLANTED"),
        )
        await repo.append(
            ScopeGuard(frozenset({DEPLOYMENT_SCOPE}), price_view=False),
            DEPLOYMENT_SCOPE,
            _decision("HD-INSTALL"),
        )
        source = StoreDecisionSource(store)
        assert source.get("HD-PLANTED") is None
        found = source.get("HD-INSTALL")
        assert found is not None
        assert found.decision_id == "HD-INSTALL"


# --- RunDecisionEmitter ---------------------------------------------------------------------------


class FailingEvents:
    def emit(self, kind: str, payload: Any, /) -> None:
        raise RuntimeError("store writer stopped")


def _committed(seq: int | None) -> Decision:
    return Decision(
        decision="block",
        rule_id="PD-2",
        reason_code=DecisionReason.NOT_IN_MANIFEST,
        seq=seq,
        row_hash=None if seq is None else f"{seq:064x}",
        destination_class="external",
        policy_class="internal",
        profile_hash=SHA,
    )


def test_seq_range_is_tracked_with_and_without_an_event_handle() -> None:
    runs = ActiveRuns()
    emitter = RunDecisionEmitter(runs)
    events = Events()
    runs.start("RUN-1", "P1", events=events)
    runs.start("RUN-2", "P1")
    assert emitter.seq_range("RUN-1") is None
    for seq, run_id in ((3, "RUN-1"), (4, "RUN-2"), (5, "RUN-1"), (9, "RUN-1")):
        emitter.emit_decision(intent(run_id=run_id), _committed(seq))
    emitter.emit_decision(intent(run_id="RUN-1"), _committed(None))  # no committed row
    assert emitter.seq_range("RUN-1") == (3, 9)
    assert emitter.seq_range("RUN-2") == (4, 4)
    assert [p.seq for _, p in events.emitted] == [3, 5, 9]
    assert emitter.seq_range("RUN-3") is None


def test_seq_range_covers_emits_that_arrive_out_of_order() -> None:
    emitter = RunDecisionEmitter(ActiveRuns())
    for seq in (5, 7, 3, 4):  # threads can emit in another order than the chain's
        emitter.emit_decision(intent(run_id="RUN-1"), _committed(seq))
    assert emitter.seq_range("RUN-1") == (3, 7)


def test_a_failed_event_write_is_kept_for_the_run_end() -> None:
    runs = ActiveRuns()
    emitter = RunDecisionEmitter(runs)
    runs.start("RUN-1", "P1", events=FailingEvents())
    runs.start("RUN-2", "P1", events=Events())
    emitter.emit_decision(intent(run_id="RUN-1"), _committed(1))  # does not raise
    emitter.emit_decision(intent(run_id="RUN-2"), _committed(2))
    assert emitter.failures == (("RUN-1", "RuntimeError"),)
    assert emitter.seq_range("RUN-1") == (1, 1)
    emitter.raise_failures("RUN-2")  # another run is clean
    with pytest.raises(RuntimeError, match="store writer stopped"):
        emitter.raise_failures("RUN-1")
    emitter.raise_failures("RUN-1")  # raised once
    assert emitter.failures == (("RUN-1", "RuntimeError"),)


async def _blocked_call(rt: DeploymentRuntime, run_id: str) -> None:
    context = rt.fetch_call_context(RunBinding(run_id, "req-1", "corr-1", "proj-1", "scope-1"))
    client = rt.http_client("product_discovery", "fetch.page")
    with (
        context(
            caller="product_discovery",
            purpose="fetch.page",
            channel="core.fetch",
            call_kind="fetch",
            field_paths=(),
        ),
        pytest.raises(EgressBlocked),  # the guard's answer, not the lost event
    ):
        await client.get("https://maker.example/sheet")


@pytest.mark.asyncio
async def test_run_ended_raises_a_lost_decision_event(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        rt = rig.rt
        try:
            rt.runs.start(NODE_RUN, "proj-1", events=FailingEvents())
            await _blocked_call(rt, NODE_RUN)
            [row] = rig.rows()
            assert rt.emitter.seq_range(NODE_RUN) == (row["seq"], row["seq"])
            with pytest.raises(RuntimeError, match="store writer stopped"):
                await rt.run_ended(NODE_RUN)
            assert rt.runs.get(NODE_RUN) is None  # pruned also when the run end raises
        finally:
            await rt.close()


@pytest.mark.asyncio
async def test_close_raises_a_lost_decision_event_of_a_live_run(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        rig.rt.runs.start(NODE_RUN, "proj-1", events=FailingEvents())
        await _blocked_call(rig.rt, NODE_RUN)
        with pytest.raises(RuntimeError, match="store writer stopped"):
            await rig.rt.close()
        await rig.rt.close()  # closed once
