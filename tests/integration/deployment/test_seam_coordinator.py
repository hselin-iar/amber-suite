"""Seam amber.deployment -> core/coordinator (DOC3-private_deployment §P.3.7, §P.11): a real
Coordinator with the deployment hooks over a real runtime (shipped config copy, real store, real
ChainWriter, probe fixtures, recording transport). Synthetic data only."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from amber.core.contract.envelope import Envelope, ModelRuntime, Request
from amber.core.contract.registries import ErrorCode
from amber.core.coordinator import ControlCommand, ControlResult, Coordinator
from amber.core.events import MemoryEventLog
from amber.core.specialist import RunContext
from amber.core.store import Store
from amber.core.store import schema as t
from amber.core.store.repos.deployment import SecurityEventRepo
from amber.core.wiring import build_llm_gateway
from amber.deployment import deployment_hooks
from amber.deployment.admission import PostureCache
from amber.deployment.config import PrivateCapabilities
from amber.deployment.models import CheckResult, PostureResult
from tests.integration.coordinator.harness import (
    OPERATOR,
    ChainToy,
    ToyWiring,
    handoff,
    request,
    tool_of,
    toy,
)
from tests.unit.deployment.dp_runtime import Remote, Rig, build, opened_store
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply
from tests.unit.llm.helpers import ENV, local, models_file

HUMAN = "human:op"
SECRET = "SYNSECRET-4242"
CANARY = "SYNCANARY-OTHER-SCOPE"


def posture_result(check_id: str, result: str) -> PostureResult:
    return PostureResult(
        check_id=check_id,
        result=result,  # type: ignore[arg-type]
        detail="synthetic",
        source_kind="profile",
        source_text="synthetic",
    )


@dataclass
class Seam:
    rig: Rig
    store: Store
    hooks: Any
    coord: Coordinator
    log: MemoryEventLog
    wiring: ToyWiring
    results: list[PostureResult]
    requests_dir: Path

    async def run(
        self, specialist: str = "bid_leveling", tool: str | None = None, **fields: Any
    ) -> Envelope:
        req = request(deployment_profile_id=fields.pop("profile_id", self.wiring_id))
        req = Request.model_validate({**req.model_dump(mode="json"), **fields})
        return await self.coord.run(
            req, access=OPERATOR, specialist=specialist, tool=tool or tool_of(specialist)
        )

    @property
    def wiring_id(self) -> str:
        return self.coord.active_profile

    async def control(
        self, command: str, command_id: str = "C-1", actor: str = HUMAN, **args: Any
    ) -> ControlResult:
        return await self.coord.control(
            ControlCommand(command_id=command_id, command=command, args=args),  # type: ignore[arg-type]
            actor=actor,
            roles=("operator",),
        )

    async def events(self, rule_id: str) -> list[str]:
        await self.rig.rt.security_events.drain()
        return [e.caller for e in SecurityEventRepo(self.store).open_events(rule_id=rule_id)]


@asynccontextmanager
async def seam(
    tmp_path: Path,
    *specialists: type[ChainToy],
    kind: str = "private",
    results: Sequence[PostureResult] | None = None,
    refresh: bool = True,
    check: CheckResult | None = None,
    remote: Remote | None = None,
    wiring_class: type[ToyWiring] = ToyWiring,
    validated: bool = True,
    validated_only: Sequence[str] | None = None,
) -> AsyncGenerator[Seam]:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store, kind=kind, remote=remote)
        rt = rig.rt
        current = list(results if results is not None else [posture_result("RT-01", "pass")])
        cache = PostureCache(lambda: current, rig.clock, 90.0)
        hooks = deployment_hooks(
            rt,
            store=store,
            requests_dir=tmp_path / "requests",
            posture=cache,
            check=None if check is None else (lambda _target: check),
            capabilities=_validated(
                [s for s in specialists if validated_only is None or s.id in validated_only]
            )
            if validated
            else None,
        )
        if refresh:
            await hooks.refresh_posture()
        view = rt.profile.view
        wiring = wiring_class(profiles={view.id: view})
        log = MemoryEventLog()
        coord = Coordinator(
            wiring,
            log=log,
            active_profile=view.id,
            registry={s.id: s for s in specialists},
            hooks=hooks,
        )
        try:
            yield Seam(rig, store, hooks, coord, log, wiring, current, tmp_path / "requests")
        finally:
            await rt.close()


def _validated(specialists: Sequence[type[ChainToy]]) -> PrivateCapabilities:
    """The toys' tools as a person would mark them after parity (the shipped list has none)."""
    return PrivateCapabilities.model_validate(
        {
            "version": "pc-syn",
            "basis": "synthetic",
            "specialists": {
                s.id: {
                    "tools": {tool: "validated" for tool in s.tools},
                    "decision_ref": "syn",
                    "basis": "synthetic",
                }
                for s in specialists
            },
        }
    )


def codes(env: Envelope) -> list[tuple[str, str]]:
    return [(str(e.code), e.message) for e in env.errors]


def refused(env: Envelope, needle: str) -> None:
    assert env.status == "blocked"
    assert [c for c, m in codes(env) if needle in m] == [ErrorCode.POLICY_BLOCKED]


# --- admission -----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_clean_private_run_is_admitted(tmp_path: Path) -> None:
    bl = toy("bid_leveling")
    async with seam(tmp_path, bl) as s:
        env = await s.run()
        assert env.status == "complete", codes(env)
        assert len(bl.contexts) == 1
        assert s.rig.rt.runs.get(env.run.run_id) is None  # pruned at run end


@pytest.mark.asyncio
async def test_profile_mismatch_is_reported_once(tmp_path: Path) -> None:
    bl = toy("bid_leveling")
    async with seam(tmp_path, bl) as s:
        env = await s.run(profile_id="cloud")
        refused(env, "active profile")
        assert len(env.errors) == 1
        assert bl.contexts == []


@pytest.mark.asyncio
async def test_online_mode_is_forbidden_in_private(tmp_path: Path) -> None:
    bl = toy("bid_leveling")
    async with seam(tmp_path, bl) as s:
        env = await s.run(mode="ONLINE")
        refused(env, "WEB_MODE_FORBIDDEN")
        assert bl.contexts == []


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["missing", "stale", "failing"])
async def test_pd15_blocks_run_start(tmp_path: Path, state: str) -> None:
    bl = toy("bid_leveling")
    results = [posture_result("RT-02", "fail")] if state == "failing" else None
    async with seam(tmp_path, bl, results=results, refresh=state != "missing") as s:
        if state == "stale":
            s.rig.clock.advance(91)
        env = await s.run()
        refused(env, "PD-15")
        assert bl.contexts == []


@pytest.mark.asyncio
async def test_pd21_names_the_telemetry_checks(tmp_path: Path) -> None:
    results = [posture_result("RT-11", "fail"), posture_result("RT-01", "pass")]
    async with seam(tmp_path, toy("bid_leveling"), results=results) as s:
        refused(await s.run(), "PD-21")


@pytest.mark.asyncio
async def test_not_validated_capability_blocks_a_private_run(tmp_path: Path) -> None:
    bl = toy("bid_leveling")
    async with seam(tmp_path, bl, validated=False) as s:  # the shipped capability list
        refused(await s.run(), "private_capability_not_validated")
        assert bl.contexts == []


@pytest.mark.asyncio
async def test_a_not_validated_handoff_target_does_not_run(tmp_path: Path) -> None:
    """The entry tool is validated, the specialist it hands off to is not (PD-20 per node)."""
    lt = toy("lead_time_prediction")
    bl = toy("bid_leveling", handoffs=[handoff("lead_time_prediction", reason="BL-HO-2")])
    async with seam(tmp_path, bl, lt, validated_only=("bid_leveling",)) as s:
        view = s.rig.rt.profile.view  # private gates handoffs for the operator; release them
        s.wiring.profiles[view.id] = view.model_copy(update={"handoff_gate": "auto"})
        env = await s.run(options={"size_hint": "medium"})
        refused(env, "private_capability_not_validated")
        assert len(bl.contexts) == 1
        assert lt.contexts == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "key", ["allowlist", "model_registry", "class_registry", "manifest", "profile"]
)
async def test_pd9_refuses_policy_keys_in_a_task(tmp_path: Path, key: str) -> None:
    bl = toy("bid_leveling")
    async with seam(tmp_path, bl, kind="cloud") as s:
        env = await s.run(task={"label": "x", key: []})
        refused(env, "PD-9")
        assert bl.contexts == []
        assert await s.events("PD-9") == ["amber"]


@pytest.mark.asyncio
async def test_pd9_refuses_a_control_carrying_policy_keys_only(tmp_path: Path) -> None:
    async with seam(tmp_path, toy("bid_leveling")) as s:
        result = await s.control("set_budget", allowlist=["x"])
        assert result.state == "rejected"
        assert "PD-9" in (result.reason or "")
        assert await s.events("PD-9") == [HUMAN]
        other = await s.control("pause_run", command_id="C-2")
        assert other.state == "rejected"
        assert "no run" in (other.reason or "")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields",
    [
        {"document_ids": ["SYS-" + "A" * 26]},
        {"project_id": "SYS-deployment"},
        {"package_id": "SYS-deployment"},
    ],
)
async def test_caller_supplied_sys_ids_are_refused(tmp_path: Path, fields: dict[str, Any]) -> None:
    bl = toy("bid_leveling")
    async with seam(tmp_path, bl, kind="cloud") as s:
        refused(await s.run(**fields), "SYS-")
        assert bl.contexts == []


# --- envelope guard ------------------------------------------------------------------------------


def _calls_model(base: type[ChainToy]) -> type[ChainToy]:
    """The toy, calling the private `small` model through a wired gateway in its core stage."""

    class Calls(base):  # type: ignore[valid-type,misc]
        gateway: Any = None

        async def post_core(self, tool: str, outcome: Any, ctx: RunContext) -> Any:
            await Calls.gateway.chat(
                "small", [{"role": "user", "content": "synthetic question"}], ctx=ctx
            )
            return await super().post_core(tool, outcome, ctx)

    Calls.contexts = base.contexts
    return Calls


async def _model_run(tmp_path: Path) -> tuple[Envelope, Any]:
    server = FakeOpenAIServer().script(Reply(content="synthetic answer"))
    inner = server.transport()
    spec = _calls_model(toy("spec_submittal_compliance"))
    async with seam(tmp_path, spec, remote=Remote(inner.handle_request)) as s:
        rt = s.rig.rt
        await rt.poll_health()
        entry = next(e for e in rt.profile.file.model_registry if e.alias == "small")
        models = models_file({"private": {"small": local("small", model_id=entry.model_id)}})
        spec.gateway = build_llm_gateway(models, "private", runtime=rt, environ=ENV)  # type: ignore[attr-defined]
        env = await s.run("spec_submittal_compliance")
        return env, entry


@pytest.mark.asyncio
async def test_pd19_passes_a_run_on_the_registered_verified_model(tmp_path: Path) -> None:
    env, entry = await _model_run(tmp_path)
    assert env.status == "complete", codes(env)
    assert env.model_runtime is not None
    assert (env.model_runtime.location, env.model_runtime.model) == ("LOCAL", entry.model_id)
    assert env.run.weights_sha256 == entry.weights_sha256
    assert env.run.egress_log_ref is not None
    assert env.run.egress_log_ref.startswith("egresslog:")
    assert env.findings


@pytest.mark.asyncio
async def test_run_maps_are_pruned_at_run_end_and_a_replay_keeps_its_facts(tmp_path: Path) -> None:
    server = FakeOpenAIServer().script(Reply(content="synthetic answer"))
    inner = server.transport()
    spec = _calls_model(toy("spec_submittal_compliance"))
    async with seam(tmp_path, spec, remote=Remote(inner.handle_request)) as s:
        rt = s.rig.rt
        await rt.poll_health()
        entry = next(e for e in rt.profile.file.model_registry if e.alias == "small")
        models = models_file({"private": {"small": local("small", model_id=entry.model_id)}})
        spec.gateway = build_llm_gateway(models, "private", runtime=rt, environ=ENV)  # type: ignore[attr-defined]
        first = await s.run("spec_submittal_compliance", request_id="REQ-PRUNE-1")
        assert first.status == "complete", codes(first)
        assert s.hooks._scopes == {}  # pyright: ignore[reportPrivateUsage]
        assert [r for r in rt.runs._runs if not r.startswith("SYS-")] == []  # pyright: ignore[reportPrivateUsage]

        replay = await s.run("spec_submittal_compliance", request_id="REQ-PRUNE-1")
        assert replay.run.run_id != first.run.run_id  # a new package run over replayed nodes
        assert replay.status == "complete", codes(replay)
        assert replay.run.egress_log_ref == first.run.egress_log_ref
        assert replay.run.weights_sha256 == entry.weights_sha256
        assert replay.model_runtime == first.model_runtime


@asynccontextmanager
async def _follow_up_with_model(tmp_path: Path) -> AsyncGenerator[tuple[Seam, ChainToy, Any]]:
    """A private parent whose only model use is in its follow-up child, approved and not yet
    started. Yields the seam, the child specialist and the registry's `small` entry."""
    server = FakeOpenAIServer().script(Reply(content="synthetic answer"))
    inner = server.transport()
    child = _calls_model(toy("product_discovery"))
    parent = toy(
        "spec_submittal_compliance",
        handoffs=[handoff("product_discovery", mode="follow_up", reason="SC-HO-2")],
    )
    async with seam(tmp_path, parent, child, remote=Remote(inner.handle_request)) as s:
        rt = s.rig.rt
        await rt.poll_health()
        entry = next(e for e in rt.profile.file.model_registry if e.alias == "small")
        models = models_file({"private": {"small": local("small", model_id=entry.model_id)}})
        child.gateway = build_llm_gateway(models, "private", runtime=rt, environ=ENV)  # type: ignore[attr-defined]
        first = await s.run("spec_submittal_compliance")
        (gate,) = [o for o in first.open_items if o.reason_code == "POLICY_DECISION_NEEDED"]
        hid = gate.needed.rsplit(" ", 1)[-1]
        assert (await s.control("approve_handoff", handoff_id=hid)).state == "applied"
        yield s, child, entry  # type: ignore[misc]


@pytest.mark.asyncio
async def test_pd19_counts_the_models_of_a_follow_up_child(tmp_path: Path) -> None:
    async with _follow_up_with_model(tmp_path) as (s, child, entry):
        for _ in range(2):  # the second call replays the child
            env = await s.run("spec_submittal_compliance")
            assert env.status == "complete", (codes(env), env.checks_run)
            assert env.run.weights_sha256 == entry.weights_sha256
            assert env.run.egress_log_ref is not None
            assert env.model_runtime is not None
            assert env.model_runtime.model == entry.model_id
        assert len(child.contexts) == 1


@pytest.mark.asyncio
async def test_posture_is_checked_again_when_a_follow_up_child_starts(tmp_path: Path) -> None:
    async with _follow_up_with_model(tmp_path) as (s, child, _):
        admit_node = s.hooks.admit_node

        def go_stale(request: Request, profile: Any, specialist: str, *rest: Any) -> Any:
            verdict = admit_node(request, profile, specialist, *rest)
            if specialist == "product_discovery":
                s.rig.clock.advance(91)  # posture expires after the parent was admitted
            return verdict

        s.hooks.admit_node = go_stale
        env = await s.run("spec_submittal_compliance")
        refused(env, "PD-15")
        assert child.contexts == []


@pytest.mark.asyncio
async def test_pd19_blocks_an_envelope_claiming_a_cloud_model(tmp_path: Path) -> None:
    async with seam(tmp_path, toy("bid_leveling")) as s:
        env = await s.run()
        claimed = env.model_copy(
            update={
                "model_runtime": ModelRuntime(
                    location="CLOUD", provider="byok:x", model="m", version=None
                )
            }
        )
        blocked = s.hooks.guard_envelope(claimed, s.rig.rt.profile.view)
        assert blocked.status == "blocked"
        assert (blocked.findings, blocked.evidence) == ([], [])
        assert blocked.result_id != env.result_id
        assert [c.check_id for c in blocked.checks_run if c.result == "fail"] == ["PD-19"]
        assert await s.events("PD-19") == [env.specialist.id]
        wrong_hash = env.model_copy(
            update={"run": env.run.model_copy(update={"profile_hash": "sha256:" + "0" * 64})}
        )
        assert s.hooks.guard_envelope(wrong_hash, s.rig.rt.profile.view).status == "blocked"


@pytest.mark.asyncio
@pytest.mark.parametrize(("label", "rule"), [(SECRET, "PD-7"), (CANARY, "PD-11")])
async def test_scanner_hit_blocks_through_the_coordinator(
    tmp_path: Path, label: str, rule: str
) -> None:
    from dataclasses import replace

    from amber.deployment.config import Canary, CanarySet, SecretPattern, SecretPatternSet
    from amber.deployment.scan import OutputScanner

    bl = toy("bid_leveling")
    async with seam(tmp_path, bl, kind="cloud") as s:
        scanner = OutputScanner(
            SecretPatternSet(
                version="syn",
                basis="synthetic",
                patterns=[
                    SecretPattern(pattern_id="SYN-1", regex="SYNSECRET-[0-9]+", basis="synthetic")
                ],
            ),
            CanarySet(
                canary_set_id="SYN-CANARY-T",
                basis="synthetic",
                canaries=[Canary(canary_id="c1", scope_id="P-OTHER", value=CANARY)],
            ),
            token_length=64,
            instruction_patterns=[],
        )
        s.hooks.rt = replace(s.hooks.rt, scanner=scanner)
        env = await s.run(request_id=f"REQ-{label}")
        assert env.status == "blocked"
        assert (env.findings, env.evidence) == ([], [])
        assert rule in {c.check_id for c in env.checks_run if c.result == "fail"}
        assert await s.events(rule)


@pytest.mark.asyncio
async def test_a_canary_hit_quarantines_the_scope_for_later_runs_and_nodes(tmp_path: Path) -> None:
    from dataclasses import replace

    from amber.deployment.config import Canary, CanarySet, SecretPatternSet
    from amber.deployment.scan import OutputScanner

    bl = toy("bid_leveling")
    async with seam(tmp_path, bl, kind="cloud") as s:
        scanner = OutputScanner(
            SecretPatternSet(version="syn", basis="synthetic", patterns=[]),
            CanarySet(
                canary_set_id="SYN-CANARY-T",
                basis="synthetic",
                canaries=[Canary(canary_id="c1", scope_id="P-OTHER", value=CANARY)],
            ),
            token_length=64,
            instruction_patterns=[],
        )
        s.hooks.rt = replace(s.hooks.rt, scanner=scanner)
        clean = await s.run(request_id="REQ-CLEAN-1")
        assert clean.status != "blocked"
        leaked = await s.run(request_id=f"REQ-{CANARY}")
        assert leaked.status == "blocked"

        after = await s.run(request_id="REQ-CLEAN-2")
        refused(after, "PD-11")
        node = s.hooks.admit_node(
            request(request_id="REQ-CLEAN-3"),
            s.rig.rt.profile.view,
            bl.id,
            tool_of(bl.id),
            "RUN-SYN-NODE",
        )
        assert node is not None
        assert "PD-11" in node.message
        assert node.code == ErrorCode.POLICY_BLOCKED

        other = await s.run(request_id="REQ-CLEAN-4", project_id="P-ELSEWHERE")
        assert "PD-11" not in " ".join(m for _, m in codes(other))


# --- profile switch (PD-22) ----------------------------------------------------------------------

GREEN = CheckResult(green=True, profile_hash="sha256:" + "a" * 64, detail="ok")
RED = CheckResult(green=False, profile_hash=None, detail="synthetic red")


def decisions(store: Store) -> list[dict[str, Any]]:
    with store.read() as conn:
        return [dict(r) for r in conn.execute(select(t.human_decision)).mappings()]


@pytest.mark.asyncio
async def test_switch_writes_the_decision_then_the_request_file(tmp_path: Path) -> None:
    async with seam(tmp_path, toy("bid_leveling"), check=GREEN) as s:
        result = await s.control("switch_profile", profile_id="cloud", confirm="SWITCH cloud")
        assert result.state == "applied", result.reason
        assert result.detail["state"] == "awaiting_host_restart"
        assert s.coord.active_profile == "private"
        (row,) = decisions(s.store)
        assert (row["scope_id"], row["decided_by"], row["kind"]) == (
            "SYS-deployment",
            HUMAN,
            "policy_change",
        )
        assert row["decision"]["change_kind"] == "switch_profile"
        assert row["decision"]["new_profile_hash"] == GREEN.profile_hash
        written = json.loads((s.requests_dir / "switch_request.json").read_text())
        assert written == {
            "decision_id": row["decision_id"],
            "target_profile_id": "cloud",
            "new_profile_hash": GREEN.profile_hash,
        }
        assert [p.name for p in s.requests_dir.iterdir()] == ["switch_request.json"]
        again = await s.control("switch_profile", profile_id="cloud", confirm="SWITCH cloud")
        assert again == result
        assert len(decisions(s.store)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("actor", "args", "check", "needle"),
    [
        ("caller:amber", {"profile_id": "cloud", "confirm": "SWITCH cloud"}, GREEN, "human"),
        ("human:", {"profile_id": "cloud", "confirm": "SWITCH cloud"}, GREEN, "human"),
        (HUMAN, {"profile_id": "cloud"}, GREEN, "SWITCH cloud"),
        (HUMAN, {"profile_id": "cloud", "confirm": "cloud"}, GREEN, "SWITCH cloud"),
        (HUMAN, {"profile_id": "cloud", "confirm": "SWITCH cloud"}, RED, "synthetic red"),
        (HUMAN, {"profile_id": "../x", "confirm": "SWITCH ../x"}, GREEN, "unknown profile"),
        (HUMAN, {}, GREEN, "profile_id"),
    ],
)
async def test_switch_rejections_write_nothing(
    tmp_path: Path, actor: str, args: dict[str, str], check: CheckResult, needle: str
) -> None:
    async with seam(tmp_path, toy("bid_leveling"), check=check) as s:
        result = await s.control("switch_profile", actor=actor, **args)
        assert result.state == "rejected"
        assert needle in (result.reason or "")
        assert decisions(s.store) == []
        assert not s.requests_dir.exists()
        assert s.coord.active_profile == "private"


@pytest.mark.asyncio
async def test_switch_with_a_failed_decision_write_leaves_no_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from amber.core.store.repos.results import DecisionRepo

    async def boom(*_args: Any) -> None:
        raise RuntimeError("synthetic write failure")

    monkeypatch.setattr(DecisionRepo, "append", boom)
    async with seam(tmp_path, toy("bid_leveling"), check=GREEN) as s:
        result = await s.control("switch_profile", profile_id="cloud", confirm="SWITCH cloud")
        assert result.state == "rejected"
        assert "decision not recorded" in (result.reason or "")
        assert not s.requests_dir.exists()


@pytest.mark.asyncio
async def test_switch_with_an_unwritable_request_directory_is_refused(tmp_path: Path) -> None:
    async with seam(tmp_path, toy("bid_leveling"), check=GREEN) as s:
        s.requests_dir.write_text("not a directory")
        result = await s.control("switch_profile", profile_id="cloud", confirm="SWITCH cloud")
        assert result.state == "rejected"
        assert "request file not written" in (result.reason or "")
        assert len(decisions(s.store)) == 1


@pytest.mark.asyncio
async def test_default_check_refuses_a_target_with_unresolved_decisions(tmp_path: Path) -> None:
    async with seam(tmp_path, toy("bid_leveling")) as s:
        result = await s.control("switch_profile", profile_id="cloud", confirm="SWITCH cloud")
        assert result.state == "rejected"
        assert "decision" in (result.reason or "")


@pytest.mark.asyncio
async def test_a_node_envelope_is_scanned_against_its_own_scope(tmp_path: Path) -> None:
    from dataclasses import replace

    from amber.deployment.config import Canary, CanarySet, SecretPatternSet
    from amber.deployment.scan import OutputScanner

    own = "SYNCANARY-OWN-SCOPE"
    home = request(request_id="REQ-NODE-1").project_id
    async with seam(tmp_path, toy("bid_leveling"), kind="cloud") as s:
        scanner = OutputScanner(
            SecretPatternSet(version="syn", basis="synthetic", patterns=[]),
            CanarySet(
                canary_set_id="SYN-CANARY-T",
                basis="synthetic",
                canaries=[
                    Canary(canary_id="own", scope_id=home, value=own),
                    Canary(canary_id="other", scope_id="P-OTHER", value=CANARY),
                ],
            ),
            token_length=64,
            instruction_patterns=[],
        )
        s.hooks.rt = replace(s.hooks.rt, scanner=scanner)
        clean = await s.run(request_id="REQ-NODE-1")

        def node(run_id: str, text: str) -> Envelope:
            s.hooks.run_started(run_id, request(request_id="REQ-NODE-1"), None)
            env = clean.model_copy(
                update={"summary": text, "run": clean.run.model_copy(update={"run_id": run_id})}
            )
            return s.hooks.guard_envelope(env, s.rig.rt.profile.view)

        assert node("RUN-SYN-NODE-A", own).status == clean.status  # its own canary
        assert not s.hooks.rt.guard.quarantined(home)
        assert node("RUN-SYN-NODE-B", CANARY).status == "blocked"
        assert s.hooks.rt.guard.quarantined(home)
