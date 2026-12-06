"""Seams core/llm and core/fetch -> amber.deployment through `core/wiring.py` (A12 12d-1): the
`LLMGateway` and `HttpFetch` that wiring builds from a `DeploymentRuntime` (shipped config copy,
real store, real `ChainWriter`, `ProbeFileWeights`, `ProbeHealth`) send every request through
the runtime's guard. Each side shows one allowed and one blocked egress; without a runtime the
gateway keeps the A5 stub."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from amber.core import errors
from amber.core.contract.registries import ErrorCode
from amber.core.fetch.fetch_http import HostPacer
from amber.core.llm import EgressDenied, ModelUnavailable
from amber.core.llm.egress_stub import call_context as stub_call_context
from amber.core.wiring import build_http_fetch, build_llm_gateway
from amber.deployment import EgressBlocked, egress
from amber.deployment.runtime import RunBinding
from tests.unit.deployment.dp_helpers import read, write
from tests.unit.deployment.dp_runtime import Remote, build, config_root, opened_store
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply
from tests.unit.llm.helpers import ENV, FakeCtx, FakeRequest, cloud, local, models_file

PRIVATE_IDS = {a: f"TBD-local-{a}" for a in ("small", "mid", "strong", "reviewer")}
MESSAGES = [{"role": "user", "content": "synthetic question"}]
RUN = RunBinding("RUN-1", "req-1", "corr-1", "proj-1", "scope-a")
CTX = FakeCtx(
    run_id=RUN.run_id,
    specialist_id="spec_submittal_compliance",
    request=FakeRequest(project_id=RUN.project_id),
)
URL = "https://maker.example/sheet"


def _models() -> Any:
    return models_file({"private": {a: local(a, model_id=m) for a, m in PRIVATE_IDS.items()}})


def _pacer() -> HostPacer:
    time = [0.0]

    async def sleep(delay: float) -> None:
        time[0] += delay

    return HostPacer(1, lambda: time[0], sleep)


@pytest.mark.asyncio
async def test_wired_gateway_allows_verified_local_and_blocks_unverified(tmp_path: Path) -> None:
    server = FakeOpenAIServer().script(Reply(content="synthetic answer"))
    inner = server.transport()
    remote = Remote(inner.handle_request)
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store, remote=remote)
        rt = rig.rt
        try:
            rt.runs.start(RUN.run_id, RUN.project_id)
            await rt.poll_health()  # PD-13: health cached ok
            gateway = build_llm_gateway(_models(), "private", runtime=rt, environ=ENV)
            result = await gateway.chat("small", MESSAGES, ctx=CTX)
            assert result.text == "synthetic answer"
            with pytest.raises(EgressDenied) as info:
                await gateway.chat("mid", MESSAGES, ctx=CTX)
            mapped = errors.map_exception(info.value)
            assert (mapped.code, mapped.retryable) == (ErrorCode.EGRESS_DENIED, False)
            assert len(server.requests) == 1
            model_rows = [r for r in rig.rows() if r["channel"] == "core.llm"]
            assert [
                (r["decision"], r["rule_id"], r["reason_code"], r["model_id"]) for r in model_rows
            ] == [
                ("allow", "ALLOW", "OK_LOCAL", "TBD-local-small"),
                ("block", "PD-14", "WEIGHTS_HASH_MISMATCH", "TBD-local-mid"),
            ]
            assert {(r["caller"], r["run_id"]) for r in model_rows} == {
                ("spec_submittal_compliance", RUN.run_id)
            }
        finally:
            await rt.close()


@pytest.mark.asyncio
async def test_wired_gateway_is_model_unavailable_while_health_is_unknown(tmp_path: Path) -> None:
    """The gateway's health dependency is the runtime's ProbeHealth: a LOCAL alias whose service
    was never polled ok is MODEL_UNAVAILABLE (retryable) before any request or row."""
    server = FakeOpenAIServer().script(Reply(content="never"))
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store, remote=Remote(server.transport().handle_request))
        try:
            rig.rt.runs.start(RUN.run_id, RUN.project_id)
            gateway = build_llm_gateway(_models(), "private", runtime=rig.rt, environ=ENV)
            with pytest.raises(ModelUnavailable) as info:
                await gateway.chat("small", MESSAGES, ctx=CTX)
            mapped = errors.map_exception(info.value)
            assert (mapped.code, mapped.retryable) == (ErrorCode.MODEL_UNAVAILABLE, True)
            assert server.requests == []
            assert rig.rows() == []
        finally:
            await rig.rt.close()


def test_unwired_cloud_gateway_keeps_the_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(egress, "_guard", None)
    models = models_file({"cloud": {"small": cloud("small")}})
    gateway = build_llm_gateway(models, "cloud", environ=ENV)
    assert gateway._call_context is stub_call_context  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("profile_id", ["private", "hybrid", "hybrid_test"])
def test_unwired_private_or_hybrid_gateway_is_refused(
    profile_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(egress, "_guard", None)
    models = models_file({profile_id: {"small": local("small")}})
    with pytest.raises(RuntimeError, match="needs the deployment runtime"):
        build_llm_gateway(models, profile_id, environ=ENV)


@pytest.mark.asyncio
async def test_unwired_gateway_is_refused_once_a_guard_is_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store, kind="cloud", core_subnet=None)
        try:
            monkeypatch.setattr(egress, "_guard", rig.rt.guard)
            models = models_file({"cloud": {"small": cloud("small")}})
            with pytest.raises(RuntimeError, match="guard is installed"):
                build_llm_gateway(models, "cloud", environ=ENV)
        finally:
            await rig.rt.close()


@pytest.mark.asyncio
async def test_wired_fetch_is_blocked_in_private(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store)
        try:
            rig.rt.runs.start(RUN.run_id, RUN.project_id)
            http = build_http_fetch(rig.rt, RUN, caller="product_discovery", pacer=_pacer())
            with pytest.raises(EgressBlocked):
                await http.get(URL, "fetch.page")
            assert rig.remote.requests == []
            [row] = rig.rows()
            assert (row["decision"], row["rule_id"], row["reason_code"], row["channel"]) == (
                "block",
                "PD-2",
                "NOT_ON_ALLOWLIST",
                "core.fetch",
            )
            assert (row["run_id"], row["request_id"]) == (RUN.run_id, RUN.request_id)
        finally:
            await rig.rt.close()


def _cloud_root(tmp_path: Path) -> Path:
    """Cloud copy with one allowlisted fetch host declared by product_discovery, a class row for
    its field, and signed synthetic secret patterns and canaries (with the shipped placeholders
    every external call is blocked, U2)."""
    root = config_root(tmp_path)
    profile_path = root / "profiles" / "cloud.yaml"
    profile = read(profile_path)
    profile["allowlist"].append(
        {
            "entry_id": "maker-web",
            "kind": "fetch",
            "host": "maker.example",
            "port": 443,
            "max_class": "public",
            "decision_ref": "syn-dec",
        }
    )
    write(profile_path, profile)
    manifest_path = root / "egress_manifests" / "product_discovery.yaml"
    manifest = read(manifest_path)
    manifest["entries"].append(
        {
            "kind": "fetch",
            "purpose": "fetch.page",
            "destination_ref": "maker-web",
            "max_class": "public",
            "fields_sent": ["query"],
        }
    )
    write(manifest_path, manifest)
    deployment = root / "deployment"
    registry = read(deployment / "class_registry.yaml")
    registry["rows"] = {"query": {"policy_class": "public", "basis": "synthetic"}}
    write(deployment / "class_registry.yaml", registry)
    write(
        deployment / "secret_patterns.yaml",
        {
            "version": "syn-1",
            "basis": "synthetic signed test set",
            "patterns": [{"pattern_id": "syn.key", "regex": "SYNKEY-[0-9a-f]{16}", "basis": "s"}],
        },
    )
    [canary_file] = sorted((deployment / "canaries").glob("*.yaml"))
    canaries = read(canary_file)
    canaries["basis"] = "synthetic signed test set"
    canaries["canaries"] = [{"canary_id": "C-1", "scope_id": "SCOPE-X", "value": "zq-canary-1"}]
    write(canary_file, canaries)
    return root


@pytest.mark.asyncio
async def test_wired_fetch_is_allowed_when_declared_and_allowlisted(tmp_path: Path) -> None:
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store, kind="cloud", root=_cloud_root(tmp_path), core_subnet=None)
        try:
            rig.rt.runs.start(RUN.run_id, RUN.project_id)
            http = build_http_fetch(rig.rt, RUN, caller="product_discovery", pacer=_pacer())
            response = await http.get(URL, "fetch.page")
            assert response.status_code == 200
            with pytest.raises(EgressBlocked):
                await http.get("https://elsewhere.example/x", "fetch.page")
            assert [r.url.host for r in rig.remote.requests] == ["maker.example"]
            assert [
                (r["destination"], r["destination_class"], r["decision"], r["rule_id"])
                for r in rig.rows()
            ] == [
                ("maker.example:443", "external", "allow", "ALLOW"),
                ("elsewhere.example:443", "external", "block", "PD-2"),
            ]
            await rig.rt.run_ended(RUN.run_id)  # flush: the DB holds every mirror row
            assert rig.rt.log.verify_chain(1, 2).ok
        finally:
            await rig.rt.close()
