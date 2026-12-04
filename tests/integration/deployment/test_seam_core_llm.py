"""Seam core/llm -> amber.deployment (DOC3-private_deployment §P.11, L4): `LLMGateway` with the
real `get_http_client` and `call_context`, the real guard and EgressLog writer, and a recording
fake OpenAI-compatible server. An allowed chat commits one row; a block surfaces as
EGRESS_DENIED with zero bytes at the server; MODEL_UNAVAILABLE leaves no row."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from amber.core import errors
from amber.core.contract.registries import ErrorCode
from amber.core.llm import EgressDenied, LLMGateway, ModelUnavailable
from amber.deployment import AuditUnavailable, GuardNotInstalled, egress, http_client_factory
from amber.deployment.config import HybridRedactionTable
from tests.integration.deployment.dp_seam import (
    _CALLER,  # pyright: ignore[reportPrivateUsage]
    Recorder,
    SeamRig,
    build,
    llm_context,
)
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply
from tests.unit.llm.helpers import ENV, FakeCtx, FakeRequest, cloud, local, models_file

ALPHA: dict[str, Any] = {
    "entry_id": "byok-alpha",
    "kind": "model",
    "host": "api.alpha.example",
    "port": 443,
    "path_prefix": "/v1",
    "max_class": "public",
    "decision_ref": "syn-dec",
}
MESSAGES = [{"role": "user", "content": "synthetic question"}]
CTX = FakeCtx(
    run_id="run-1",
    specialist_id="spec_submittal_compliance",
    request=FakeRequest(project_id="proj-1"),
)
PRIVATE_IDS = {a: f"TBD-local-{a}" for a in ("small", "mid", "strong", "reviewer")}
LLM_ENTRY: dict[str, Any] = {
    "kind": "model",
    "purpose": "llm.chat",
    "destination_ref": "local:llm",
    "max_class": "confidential",
    "fields_sent": ["item.*", "query"],
}


def _private(tmp_path: Path) -> tuple[SeamRig, LLMGateway, FakeOpenAIServer, Recorder]:
    rig = build(tmp_path, "private", manifests={"spec_submittal_compliance": [LLM_ENTRY]})
    server = FakeOpenAIServer().script(Reply(content="synthetic answer"))
    recorder = Recorder()
    models = models_file({"private": {a: local(a, model_id=m) for a, m in PRIVATE_IDS.items()}})
    gateway = LLMGateway(
        models,
        "private",
        get_http_client=rig.factory(recorder.wrap(server.transport())),
        call_context=llm_context,
        environ=ENV,
    )
    return rig, gateway, server, recorder


@pytest.mark.asyncio
async def test_private_chat_commits_one_allow_row(tmp_path: Path) -> None:
    rig, gateway, server, _ = _private(tmp_path)
    result = await gateway.chat("small", MESSAGES, ctx=CTX, field_paths=["item.qty"])
    assert result.text == "synthetic answer"
    assert len(server.requests) == 1
    [row] = rig.rows()
    assert (row["decision"], row["destination"], row["reason_code"], row["channel"]) == (
        "allow",
        "local:llm",
        "OK_LOCAL",
        "core.llm",
    )
    assert (row["caller"], row["run_id"], row["model_id"]) == (
        "spec_submittal_compliance",
        "run-1",
        "TBD-local-small",
    )
    assert rig.writer.verify_chain(0, 1).ok
    assert len(rig.emitter.emitted) == 1


@pytest.mark.asyncio
async def test_private_block_is_egress_denied_and_sends_nothing(tmp_path: Path) -> None:
    rig, gateway, server, recorder = _private(tmp_path)
    with pytest.raises(EgressDenied) as info:
        await gateway.chat("small", MESSAGES, ctx=CTX, purpose="llm.vision")
    mapped = errors.map_exception(info.value)
    assert (mapped.code, mapped.retryable, mapped.status) == (
        ErrorCode.EGRESS_DENIED,
        False,
        "blocked",
    )
    assert recorder.requests == []
    assert server.requests == []
    [row] = rig.rows()
    assert (row["decision"], row["rule_id"], row["reason_code"]) == (
        "block",
        "PD-2",
        "NOT_IN_MANIFEST",
    )


@pytest.mark.asyncio
async def test_private_model_swap_is_blocked(tmp_path: Path) -> None:
    rig = build(tmp_path, "private", manifests={"spec_submittal_compliance": [LLM_ENTRY]})
    server = FakeOpenAIServer().script(Reply(content="x"))
    models = models_file({"private": {"small": local("small", model_id="swapped-model")}})
    gateway = LLMGateway(
        models,
        "private",
        get_http_client=rig.factory(server.transport()),
        call_context=llm_context,
        environ=ENV,
    )
    with pytest.raises(EgressDenied):
        await gateway.chat("small", MESSAGES, ctx=CTX, field_paths=["item.qty"])
    assert server.requests == []
    assert [r["rule_id"] for r in rig.rows()] == ["PD-10"]


def _cloud(tmp_path: Path) -> tuple[SeamRig, LLMGateway, FakeOpenAIServer]:
    entry = cloud("small", model_id="alpha-small-1")
    rig = build(
        tmp_path,
        "cloud",
        manifests={
            "spec_submittal_compliance": [
                {
                    "kind": "model",
                    "purpose": "llm.chat",
                    "destination_ref": "byok-alpha",
                    "max_class": "internal",
                    "fields_sent": ["item.*"],
                }
            ]
        },
        models=[{**entry, "alias": "small"}],
        allowlist=[ALPHA],
    )
    server = FakeOpenAIServer().script(Reply(content="cloud answer"))
    gateway = LLMGateway(
        models_file({"cloud": {"small": entry}}),
        "cloud",
        get_http_client=rig.factory(server.transport()),
        call_context=llm_context,
        environ=ENV,
    )
    return rig, gateway, server


@pytest.mark.asyncio
async def test_cloud_respects_allow_entry_max_class(tmp_path: Path) -> None:
    rig, gateway, server = _cloud(tmp_path)
    result = await gateway.chat("small", MESSAGES, ctx=CTX, field_paths=["item.qty"])
    assert result.text == "cloud answer"
    with pytest.raises(EgressDenied):
        await gateway.chat("small", MESSAGES, ctx=CTX, field_paths=["item.note"])
    assert len(server.requests) == 1
    rows = rig.rows()
    assert [(r["destination"], r["destination_class"], r["rule_id"]) for r in rows] == [
        ("api.alpha.example:443", "external", "ALLOW"),
        ("api.alpha.example:443", "external", "PD-3"),
    ]


@pytest.mark.asyncio
async def test_model_unavailable_leaves_no_external_row(tmp_path: Path) -> None:
    rig, _, server = _cloud(tmp_path)
    unsigned = cloud("small", model_id="alpha-small-1", basis="no_public_default: unsigned")
    gateway = LLMGateway(
        models_file({"cloud": {"small": unsigned}}),
        "cloud",
        get_http_client=rig.factory(server.transport()),
        call_context=llm_context,
        environ=ENV,
    )
    with pytest.raises(ModelUnavailable):
        await gateway.chat("small", MESSAGES, ctx=CTX, field_paths=["item.qty"])
    assert rig.rows() == []
    assert server.requests == []


@pytest.mark.asyncio
async def test_hybrid_redaction_the_chat_body_does_not_carry_is_blocked(tmp_path: Path) -> None:
    """The decision redacts `item.note`; the real chat body (OpenAI messages) has no such
    path, so redacting it would change nothing: the transport blocks, nothing is sent."""
    entry = cloud("small", model_id="alpha-small-1")
    rig = build(
        tmp_path,
        "hybrid",
        manifests={
            "spec_submittal_compliance": [
                {
                    "kind": "model",
                    "purpose": "llm.chat",
                    "destination_ref": "byok-alpha",
                    "max_class": "internal",
                    "fields_sent": ["item.*"],
                }
            ]
        },
        models=[{**entry, "alias": "small"}],
        allowlist=[{**ALPHA, "max_class": "internal"}],
        redaction=HybridRedactionTable.model_validate(
            {
                "version": "seam-r",
                "basis": "synthetic signed test table",
                "rules": [{"field_path": "item.note", "action": "mask", "basis": "synthetic"}],
            }
        ),
    )
    server = FakeOpenAIServer().script(Reply(content="never"))
    recorder = Recorder()
    gateway = LLMGateway(
        models_file({"hybrid": {"small": entry}}),
        "hybrid",
        get_http_client=rig.factory(recorder.wrap(server.transport())),
        call_context=llm_context,
        environ=ENV,
    )
    with pytest.raises(EgressDenied):
        await gateway.chat("small", MESSAGES, ctx=CTX, field_paths=["item.note"])
    assert recorder.requests == []
    assert [(r["decision"], r["rule_id"]) for r in rig.rows()] == [
        ("redact", "PD-18"),
        ("block", "PD-18"),
    ]


@pytest.mark.asyncio
async def test_audit_unavailable_under_the_sdk_maps_to_audit_unavailable(tmp_path: Path) -> None:
    rig, gateway, server, _ = _private(tmp_path)
    rig.writer.close()  # the next mirror write fails: chain broken, PD-5
    with pytest.raises(AuditUnavailable) as info:
        await gateway.chat("small", MESSAGES, ctx=CTX, field_paths=["item.qty"])
    mapped = errors.map_exception(info.value)
    assert (mapped.code, mapped.retryable) == (ErrorCode.AUDIT_UNAVAILABLE, False)
    assert server.requests == []


@pytest.mark.asyncio
async def test_guard_not_installed_under_the_sdk_maps_to_audit_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(egress, "_guard", None)
    server = FakeOpenAIServer().script(Reply(content="never"))
    factory = http_client_factory(inner=server.transport())
    gateway = LLMGateway(
        models_file({"private": {a: local(a, model_id=m) for a, m in PRIVATE_IDS.items()}}),
        "private",
        get_http_client=lambda caller, purpose: factory(_CALLER.validate_python(caller), purpose),
        call_context=llm_context,
        environ=ENV,
    )
    with pytest.raises(GuardNotInstalled) as info:
        await gateway.chat("small", MESSAGES, ctx=CTX, field_paths=["item.qty"])
    mapped = errors.map_exception(info.value)
    assert (mapped.code, mapped.retryable) == (ErrorCode.AUDIT_UNAVAILABLE, False)
    assert server.requests == []
