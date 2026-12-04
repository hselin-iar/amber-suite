"""`deployment.check_profile` end to end (DOC3-private_deployment §P.13 row 8, DOC4 A12 row 8):
the real `BaseSpecialist` shell, `PipelineRunner` over the empty toolset, the real `Verifier`
resolving SYS- evidence, a real `DeploymentRuntime` over a copy of the shipped config (with
`small` made verifiable by `dp_runtime.config_root`), fixture
probe and host-facts files, and a model gateway that fails on any use (zero model calls).

Regenerate the golden with `AMBER_REGEN_GOLDEN=1 uv run pytest <this file>`.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest

from amber.core.contract.envelope import Envelope, Request
from amber.core.specialist import RunContext
from amber.core.store.repos import EventContext
from amber.core.verifier.api import Verifier
from amber.core.wiring import (
    RunBlobs,
    RunEvents,
    build_run_context,
    load_jurisdiction,
    load_rulepack,
    sink_writer,
)
from amber.deployment import artefacts, bind_runtime
from amber.deployment.specialist import DeploymentSpecialist
from amber.deployment.steps import check_profile as steps
from tests.fakes import FakeBlobStore, FakeClock, FakeEventSink
from tests.integration.toy.toy import NoRegistries, NoStore
from tests.unit.deployment.dp_helpers import CONFIG
from tests.unit.deployment.dp_runtime import Rig, build, opened_store
from tests.unit.deployment.posture_rig import REQUIRED_ENV, ROUTE_OK

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "deployment"
FACTS = Path(__file__).resolve().parents[2] / "fixtures" / "deployment"
SCOPE = "SC-SYN-DP-1"
RUN_ID = "RUN-SYN-DP-CHECK_PROFILE-1"
TOOL = "deployment.check_profile"

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def api_facts(monkeypatch: pytest.MonkeyPatch) -> None:
    """api's in-process facts (RT-02 route table, RT-03 socket hook) pinned to a passing Linux
    stack, so the golden does not depend on the host running the test."""
    monkeypatch.setattr(steps, "api_route_table", lambda: ROUTE_OK)
    monkeypatch.setattr(steps, "installed_mode", lambda: "strict")


class NoModelCalls:
    """`ctx.llm` stand-in: any attribute use is recorded and fails the run."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Any:
        self.calls.append(name)
        raise AssertionError(f"check_profile used the model gateway ({name})")


class NoDocs:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"check_profile read a document ({name})")


@dataclass
class Run:
    envelope: Envelope
    sink: FakeEventSink
    llm: NoModelCalls


def _facts(tmp: Path, rig: Rig) -> None:
    """Fresh checker probe and host facts (30 s old), licences, console CI result."""
    ts = (rig.clock.now() - timedelta(seconds=30)).isoformat().replace("+00:00", "Z")
    for src, dst in (
        ("probe_checker.json", tmp / "probes" / "checker.json"),
        ("hostfacts_edge_rule.json", tmp / "hostfacts" / "edge_rule.json"),
        ("hostfacts_compose_ps.json", tmp / "hostfacts" / "compose_ps.json"),
        ("hostfacts_runtime.json", tmp / "hostfacts" / "runtime.json"),
    ):
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(json.dumps({**json.loads((FACTS / src).read_text()), "ts": ts}))
    shutil.copy(CONFIG / "licences.yaml", rig.rt.config_root / "licences.yaml")
    console = rig.rt.config_root.parent / "reports" / "gates" / "console_offline.json"
    console.parent.mkdir(parents=True, exist_ok=True)
    console.write_text(json.dumps({"passed": True}))


def _request(task: dict[str, Any] | None = None) -> Request:
    raw = json.loads((FIXTURES / "check_profile.request.json").read_text())
    if task is not None:
        raw["task"] = task
    return Request.model_validate(raw)


def _ctx(
    rig: Rig,
    req: Request,
    *,
    tool: str,
    llm: NoModelCalls,
    sink: FakeEventSink,
    run_id: str = RUN_ID,
) -> RunContext:
    clock = FakeClock()
    clock.current = rig.clock.now()
    events = RunEvents(
        EventContext(
            run_id=run_id,
            request_id=req.request_id,
            correlation_id=req.correlation_id,
            scope_id=SCOPE,
            clock=clock,
            span_id="SP-1",
            actor="agent",
            specialist="private_deployment",
            node_id="N-dp",
        ),
        sink_writer(sink),
    )
    assert req.access is not None
    return build_run_context(
        request=req,
        specialist_id="private_deployment",
        tool=tool,
        size="small",
        mode="pipeline",
        access=req.access,
        scope_ids=frozenset({SCOPE}),
        profile=rig.rt.profile.view,
        jurisdiction=load_jurisdiction("private_us_conservative"),
        rulepack=load_rulepack("deployment"),
        clock=clock,
        llm=cast(Any, llm),
        docs=cast(Any, NoDocs()),
        findings=cast(Any, NoDocs()),
        store=NoStore(),
        registries=NoRegistries(),
        events=events,
        blobs=RunBlobs(FakeBlobStore(), SCOPE),
        verifier=cast(Any, Verifier(None, prose_min_ratio=Decimal(90))),
        run_id=run_id,
    )


@pytest.fixture
def env_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """api's RT-04 variables set, so the golden's failures are config gaps only."""
    for k, v in REQUIRED_ENV.items():
        monkeypatch.setenv(k, v)


async def _run(
    tmp_path: Path,
    *,
    tool: str = TOOL,
    task: dict[str, Any] | None = None,
    run_id: str = RUN_ID,
    runtime: str | None = None,
) -> Run:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        _facts(tmp_path, rig)
        if runtime is not None:
            facts = tmp_path / "hostfacts" / "runtime.json"
            facts.write_text(json.dumps({**json.loads(facts.read_text()), "runtime": runtime}))
        bind_runtime(rig.rt)
        try:
            llm, sink = NoModelCalls(), FakeEventSink()
            req = _request(task)
            ctx = _ctx(rig, req, tool=tool, llm=llm, sink=sink, run_id=run_id)
            env = await DeploymentSpecialist().run(tool, ctx.request, ctx)
        finally:
            bind_runtime(None)
            await rig.rt.close()
    return Run(env, sink, llm)


async def test_check_profile_golden_envelope_zero_model_calls(
    tmp_path: Path, env_offline: None
) -> None:
    run = await _run(tmp_path)
    env = run.envelope
    assert run.llm.calls == []
    assert env.errors == [], env.errors
    assert artefacts.bound_run() is None
    got = env.model_dump(mode="json")
    golden = FIXTURES / "check_profile.envelope.json"
    if os.environ.get("AMBER_REGEN_GOLDEN") == "1":
        golden.write_text(json.dumps(got, indent=2, sort_keys=True) + "\n")
    assert got == json.loads(golden.read_text())
    # Every released finding cites verified SYS- evidence (nothing dropped by the verifier).
    assert not any(c.check_id == "VERIFIER" for c in env.checks_run)
    assert env.evidence
    assert all(
        e.verified and e.document_id.startswith("SYS-") for e in env.evidence if e.document_id
    )
    assert env.model_runtime is not None
    assert env.model_runtime.model_dump() == {
        "location": "LOCAL",
        "provider": "none",
        "model": "none",
        "version": "n/a",
    }
    assert env.run.mode == "pipeline"
    assert env.run.rule_pack_version.startswith("PD-1.1+")
    posture = {
        f.payload["check_id"]: f.payload["result"]
        for f in env.findings
        if f.type == "runtime_posture_check"
    }
    assert sorted(posture) == [f"RT-{n:02d}" for n in range(1, 13)]
    # Gaps of the shipped private profile fail closed (dp_runtime made only `small`'s weights
    # verifiable): approvals pending, placeholder weights and licences, no snapshot hash, no GPU
    # fact in probe schema v1.
    assert {k for k, v in posture.items() if v == "fail"} == {
        "RT-01",
        "RT-05",
        "RT-06",
        "RT-08",
        "RT-11",
    }
    assert env.status == "blocked"
    assert env.review.status == "REQUIRED"
    kinds = [e.kind for e in run.sink.events]
    assert kinds.count("deployment.posture_checked") == 12


async def test_check_profile_stale_probe_never_passes(tmp_path: Path, env_offline: None) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        _facts(tmp_path, rig)
        rig.clock.advance(3600)  # every probe and host fact is now stale
        bind_runtime(rig.rt)
        try:
            llm, sink = NoModelCalls(), FakeEventSink()
            req = _request()
            ctx = _ctx(rig, req, tool=TOOL, llm=llm, sink=sink)
            env = await DeploymentSpecialist().run(TOOL, ctx.request, ctx)
        finally:
            bind_runtime(None)
            artefacts.discard_run(RUN_ID)
            await rig.rt.close()
    results = {
        f.payload["check_id"]: f.payload["result"]
        for f in env.findings
        if f.type == "runtime_posture_check"
    }
    for check_id in ("RT-02", "RT-03", "RT-04", "RT-07", "RT-08", "RT-10"):
        assert results[check_id] == "fail", check_id
    # §P.2.4: values of a check whose facts are out of their window are `stale`.
    statuses = {
        f.payload["check_id"]: {v.status for v in f.values}
        for f in env.findings
        if f.type == "runtime_posture_check"
    }
    for check_id in ("RT-02", "RT-03", "RT-04", "RT-05", "RT-07", "RT-08", "RT-10"):
        assert statuses[check_id] == {"stale"}, check_id
    assert statuses["RT-01"] == {"ok"}
    assert env.status == "blocked"


async def test_check_profile_without_runtime_checks_is_complete(tmp_path: Path) -> None:
    run = await _run(tmp_path, task={"profile_id": "private", "include_runtime_checks": False})
    env = run.envelope
    assert [f.type for f in env.findings] == ["profile_active"]
    assert env.status == "complete"
    assert env.summary.startswith("No violations found in the")
    assert run.llm.calls == []


async def test_check_profile_reports_another_profile_without_activating_it(tmp_path: Path) -> None:
    run = await _run(tmp_path, task={"profile_id": "cloud"})
    env = run.envelope
    assert env.findings == []
    assert env.status == "complete"
    assert any(c.check_id == "RT" and c.result == "skipped" for c in env.checks_run)


async def test_check_profile_unknown_profile_is_invalid(tmp_path: Path) -> None:
    run = await _run(tmp_path, task={"profile_id": "nosuch"})
    env = run.envelope
    assert [(f.type, f.payload["detail_code"]) for f in env.findings] == [
        ("profile_invalid", "profile_file_missing")
    ]
    assert env.status == "blocked"


@pytest.mark.parametrize(
    ("tool", "task", "row"),
    [
        ("deployment.audit_run", {"run_ref": {"request_id": "REQ-SYN-1"}}, "row 10"),
        (
            "deployment.compare_runs",
            {"baseline_run_id": "RUN-SYN-A", "candidate_run_id": "RUN-SYN-B"},
            "row 16",
        ),
    ],
)
async def test_unbuilt_tools_are_blocked_not_built(
    tmp_path: Path, tool: str, task: dict[str, Any], row: str
) -> None:
    run = await _run(tmp_path, tool=tool, task=task)
    env = run.envelope
    assert env.status == "blocked"
    assert [e.code for e in env.errors] == ["POLICY_BLOCKED"]
    assert "not built" in env.errors[0].message
    assert row in env.errors[0].message
    assert run.llm.calls == []


async def test_dropped_blocking_finding_keeps_the_run_blocked(
    tmp_path: Path, env_offline: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing RT finding whose SYS evidence does not resolve is dropped by the verifier; its
    blocking severity still blocks the run and the summary never says "No violations"."""
    real = artefacts.ARTEFACTS.resolve

    def miss_posture(ev: Any, *, run_id: str | None) -> Any:
        art = artefacts.ARTEFACTS.get(ev.document_id or "")
        if art is not None and art.text.startswith("RT-"):
            return None
        return real(ev, run_id=run_id)

    monkeypatch.setattr(artefacts.ARTEFACTS, "resolve", miss_posture)
    env = (await _run(tmp_path)).envelope
    assert [f.type for f in env.findings] == ["profile_active"]
    assert sum(c.check_id == "VERIFIER" for c in env.checks_run) == 12
    assert env.status == "blocked"
    assert "No violations" not in env.summary
    assert "12 findings dropped by the verifier" in env.summary
    assert env.review.status == "REQUIRED"
    assert env.review.reviewer_role == "it_security_owner"


async def test_raised_run_leaves_no_artefact_in_scope_for_the_next_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(ctx: RunContext, state: Any) -> None:
        raise RuntimeError("posture step failed")

    first = "RUN-SYN-DP-RAISES-1"
    with monkeypatch.context() as m:
        m.setattr(steps, "posture", boom)
        failed = (await _run(tmp_path / "a", run_id=first)).envelope
    assert failed.status == "error"
    leaked = artefacts.ARTEFACTS.of_run(first)
    assert leaked, "the load step minted the profile artefact before the raise"
    ev = artefacts.evidence(leaked[0])
    assert artefacts.bound_run() == first  # the binding leaked into this task ...
    await _run(tmp_path / "b", run_id="RUN-SYN-DP-NEXT-1")
    assert artefacts.bound_run() is None  # ... and the next run's pre_core released it
    assert artefacts.resolve(ev) is None  # discarded: never in scope again
    assert not artefacts.is_live(first)
    assert not artefacts.ARTEFACTS.of_run(first)


async def test_assemble_discards_the_run_artefacts(tmp_path: Path, env_offline: None) -> None:
    await _run(tmp_path)
    assert not artefacts.ARTEFACTS.of_run(RUN_ID)
    assert not artefacts.is_live(RUN_ID)


async def test_skipped_check_values_are_missing(tmp_path: Path, env_offline: None) -> None:
    """§P.2.4: a skipped RT check's values are `missing` and cite no evidence."""
    env = (await _run(tmp_path, runtime="docker_desktop_wsl2")).envelope
    rt10 = next(f for f in env.findings if f.payload.get("check_id") == "RT-10")
    assert rt10.payload["result"] == "skipped"
    assert rt10.payload["skipped_reason"] == "docker_desktop"
    assert {v.status for v in rt10.values} == {"missing"}
    assert all(v.evidence_ids == [] for v in rt10.values)
