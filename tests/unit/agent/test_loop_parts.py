"""Unit tests for the A7 pieces: write tools, two-pass screening, repair, tool targets, V5."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from amber.core.agent import loop
from amber.core.agent.loop import (
    AgentSpec,
    RunControl,
    _harvest_ids,  # pyright: ignore[reportPrivateUsage]
    _target_values,  # pyright: ignore[reportPrivateUsage]
    agent_spec_for,
    register_agent_spec,
)
from amber.core.agent.pipeline import CoreOutcome
from amber.core.agent.repair import MAX_REPAIRS, RepairLedger, failure_of
from amber.core.agent.two_pass import AgentClaim, ClaimSet, screen_claims, verifier_claim
from amber.core.contract.base import StrictModel
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.registries import EvidenceSide, EvidenceTier, RoleAlias
from amber.core.evidence.errors import CiteError, ScopeViolation
from amber.core.llm.errors import ModelUnavailable
from amber.core.llm.gateway import ChatResult, ResolvedModel, ToolCallResult
from amber.core.llm.local_safe import lint, to_local_safe
from amber.core.tools.base import Tool, ToolSet
from amber.core.verifier.v5 import check_judgment, clear_v5_hook, register_v5_hook


def ev(eid: str = "EV-1", quote: str = "rated 480 V") -> Evidence:
    return Evidence(
        evidence_id=eid,
        tier=EvidenceTier.DOCUMENT_TEXT,
        side=EvidenceSide.REQUIREMENT,
        document_id="D-1",
        document_version_hash="sha-D-1",
        locator=Locator(page=14, bbox=(10.0, 20.0, 30.0, 40.0)),
        content_hash="c",
        quote=quote,
        verified=False,
    )


def claim(
    cid: str, ids: list[str], value: str | None = "480 V", kind: str = "extraction"
) -> AgentClaim:
    return AgentClaim.model_validate(
        {"claim_id": cid, "statement": "s", "value": value, "kind": kind, "evidence_ids": ids}
    )


# --- write tools ----------------------------------------------------------------------------------


class _Args(StrictModel):
    document_id: str


class _Out(BaseModel):
    ok: bool


def test_a_write_tool_cannot_be_defined_or_registered() -> None:
    with pytest.raises(TypeError, match="read-only"):

        class WriteTool(Tool[_Args, _Out]):  # pyright: ignore[reportUnusedClass]
            name = "write_finding"
            description = "writes"
            args_model = _Args
            result_model = _Out
            read_only: ClassVar[bool] = False

            async def run(self, args: _Args, ctx: Any) -> _Out:
                return _Out(ok=True)

    class Sneaky(Tool[_Args, _Out]):
        name = "sneaky"
        description = "read-only at class creation"
        args_model = _Args
        result_model = _Out

        async def run(self, args: _Args, ctx: Any) -> _Out:
            return _Out(ok=True)

    tool = Sneaky()
    tool.read_only = False  # type: ignore[misc]  # flipped after class creation
    with pytest.raises(TypeError, match="read-only"):
        ToolSet.of(tool)


# --- two-pass screening -------------------------------------------------------------------------


def test_pass_two_drops_claims_without_or_with_uncollected_evidence() -> None:
    ledger = {"EV-1": ev()}
    kept, dropped = screen_claims(
        [claim("a", ["EV-1"]), claim("b", []), claim("c", ["EV-1", "EV-X"]), claim("a", ["EV-1"])],
        ledger,
    )
    assert [c.claim_id for c in kept] == ["a"]
    reasons = {d.claim_id: d.reason for d in dropped}
    assert "cites no evidence" in reasons["b"]
    assert "EV-X" in reasons["c"]
    assert len(dropped) == 3  # the repeated "a" too


def test_the_claim_schema_asks_no_confidence_and_is_local_safe() -> None:
    schema = ClaimSet.model_json_schema()
    assert "confidence" not in str(schema)
    assert lint(to_local_safe(schema)) == []
    assert verifier_claim(claim("a", ["EV-1"])).value == "480 V"


# --- repair ---------------------------------------------------------------------------------------


def test_repairs_are_capped_at_two_per_claim() -> None:
    ledger = RepairLedger()
    assert MAX_REPAIRS == 2
    assert ledger.can_repair("c1")
    ledger.charge("c1")
    ledger.charge("c1")
    assert not ledger.can_repair("c1")
    assert ledger.can_repair("c2")


@dataclass
class _Result:
    evidence_id: str
    verified: bool
    message: str
    checks: dict[str, Any] = field(default_factory=lambda: {})


def test_failure_messages_are_located() -> None:
    res = _Result(
        "EV-1",
        False,
        "x",
        {
            "V1": {"status": "pass"},
            "V3": {
                "status": "fail",
                "reason": "quote says 15 s, claim says 10 s",
                "repairable": True,
            },
        },
    )
    failure = failure_of(res, ev())
    assert failure.message.startswith("V3 failed: quote says 15 s, claim says 10 s at D-1 p.14")
    assert "bbox(10.0, 20.0, 30.0, 40.0)" in failure.message
    assert failure.repairable
    scope = _Result("EV-1", False, "x", {"V1": {"status": "fail", "reason": "out of scope"}})
    assert not failure_of(scope, ev()).repairable


# --- tool targets ---------------------------------------------------------------------------------


def test_targets_are_id_arguments_and_ids_come_only_from_id_fields() -> None:
    args = {
        "document_id": "D-1",
        "locator": {"page": 1, "table_id": "T-1"},
        "evidence_ids": ["EV-1", "EV-2"],
        "expr_id": "sum_amounts",
        "quote": "free text is not a target",
    }
    found = list(_target_values(args, frozenset({"expr_id"})))
    assert found == [
        ("document_id", "D-1"),
        ("table_id", "T-1"),
        ("evidence_ids", "EV-1"),
        ("evidence_ids", "EV-2"),
    ]
    result = {
        "document_id": "D-2",
        "text": "see D-9 and T-9",
        "table_ids": ["T-3"],
        "nested": [{"finding_id": "F-1"}],
    }
    assert _harvest_ids(result) == {"D-2", "T-3", "F-1"}


def test_agent_specs_resolve_phase_then_specialist_then_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # an empty registry for this test only: the specialists' import-time specs stay registered
    monkeypatch.setattr(loop, "_SPECS", {})
    base, phase = AgentSpec(role="mid"), AgentSpec(role="small")
    register_agent_spec("compliance", base)
    register_agent_spec("compliance", phase, phase="claims")
    assert agent_spec_for("compliance", "claims") is phase
    assert agent_spec_for("compliance", "build") is base
    assert agent_spec_for("prequal", "core").role == "strong"


def test_run_control_waits_until_resumed() -> None:
    control = RunControl()

    async def scenario() -> list[str]:
        seen: list[str] = []
        control.pause()

        async def unit() -> None:
            await control.wait_resumed()
            seen.append("resumed")

        task = asyncio.create_task(unit())
        for _ in range(5):
            await asyncio.sleep(0)
        seen.append(f"waiting={control.waiting}")
        control.resume()
        await task
        return seen

    assert asyncio.run(scenario()) == ["waiting=1", "resumed"]
    assert control.waiting == 0


# --- V5 -------------------------------------------------------------------------------------------


@dataclass
class _Llm:
    label: str | None = "supported"
    calls: list[tuple[str, str]] = field(default_factory=lambda: [])

    async def check(self, claim: str, evidence_text: str, *, ctx: Any) -> Any:
        if self.label is None:
            raise ModelUnavailable("checker: placeholder", role="checker")
        self.calls.append((claim, evidence_text))
        return type("Out", (), {"label": self.label})()


@dataclass
class _Ctx:
    llm: _Llm


def test_v5_defaults_to_the_checker_through_ctx_llm() -> None:
    llm = _Llm("unsupported")
    out = asyncio.run(check_judgment("rating is 480 V", [ev()], _Ctx(llm)))  # type: ignore[arg-type]
    assert out.result == "fail"
    assert llm.calls == [("rating is 480 V", "rated 480 V")]
    ok = asyncio.run(check_judgment("x", [ev()], _Ctx(_Llm("supported"))))  # type: ignore[arg-type]
    assert ok.result == "pass"


def test_v5_without_a_checker_is_skipped_not_failed() -> None:
    out = asyncio.run(check_judgment("x", [ev()], _Ctx(_Llm(None))))  # type: ignore[arg-type]
    assert out.result == "skipped"
    assert "MODEL_UNAVAILABLE" in out.message
    no_quote = asyncio.run(check_judgment("x", [ev(quote="")], _Ctx(_Llm())))  # type: ignore[arg-type]
    assert no_quote.result == "skipped"


def test_a_registered_v5_hook_replaces_the_default_checker() -> None:
    llm = _Llm("supported")
    seen: list[str] = []

    async def reviewer(statement: str, evidence: list[Evidence]) -> str:
        seen.append(statement)
        return "unsupported"

    register_v5_hook(reviewer)
    try:
        out = asyncio.run(check_judgment("judged", [ev()], _Ctx(llm)))  # type: ignore[arg-type]
    finally:
        clear_v5_hook()
    assert out.result == "fail"
    assert seen == ["judged"]
    assert llm.calls == []


def test_unit_tool_turns_cite_error_into_observation_and_reraises_scope_violation() -> None:
    class CiteErrTool(Tool[_Args, _Out]):
        name = "cite_fail"
        description = "fails cite"
        args_model = _Args
        result_model = _Out

        async def run(self, args: _Args, ctx: Any) -> _Out:
            raise CiteError("no text under bbox")

    class ScopeTool(Tool[_Args, _Out]):
        name = "scope_fail"
        description = "fails scope"
        args_model = _Args
        result_model = _Out

        async def run(self, args: _Args, ctx: Any) -> _Out:
            raise ScopeViolation("out of scope")

    from tests.integration.toy.toy import make_context

    unit = object.__new__(loop._Unit)  # pyright: ignore[reportPrivateUsage]
    unit.toolset = ToolSet.of(CiteErrTool(), ScopeTool())
    unit.spec = AgentSpec()
    unit.steps = ()
    unit.state = loop.UnitState(unit_id="u", phase="p", data=None, prior=CoreOutcome())
    unit.cur = loop._Cursor()  # pyright: ignore[reportPrivateUsage]
    unit.cur.known_ids.add("D-1")
    unit.ctx = make_context({"label": "x"}).ctx

    obs = asyncio.run(
        unit._tool({"name": "cite_fail", "arguments": {"document_id": "D-1"}})  # pyright: ignore[reportPrivateUsage]
    )
    assert "CiteError: no text under bbox" in obs
    with pytest.raises(ScopeViolation):
        asyncio.run(
            unit._tool({"name": "scope_fail", "arguments": {"document_id": "D-1"}})  # pyright: ignore[reportPrivateUsage]
        )


def test_unit_pass1_echoes_tool_call_extra_content() -> None:
    from tests.integration.toy.toy import make_context

    extra = {"google": {"thought_signature": "sig-abc"}}

    class _ChatLlm:
        def runtime(self, role: str) -> ResolvedModel:
            return ResolvedModel(
                role=RoleAlias.MID,
                provider="byok:google",
                family="gemini",
                model_id="gemini-3.1-flash-lite",
                location="CLOUD",
                version=None,
            )

        async def chat(self, role: str, messages: Any, **kwargs: Any) -> ChatResult:
            return ChatResult(
                role=RoleAlias.MID,
                provider="byok:google",
                model_id="gemini-3.1-flash-lite",
                location="CLOUD",
                text="",
                parsed=None,
                tool_calls=[
                    ToolCallResult(
                        id="tc-1",
                        name="list_documents",
                        arguments_json="{}",
                        arguments={},
                        extra_content=extra,
                    ),
                    ToolCallResult(
                        id="tc-2",
                        name="list_documents",
                        arguments_json="{}",
                        arguments={},
                        extra_content=None,
                    ),
                ],
                finish_reason="tool_calls",
                tokens_in=10,
                tokens_out=5,
                latency_ms=20,
                cost_estimate=None,
                call_ids=["c-1"],
                two_step=False,
                repairs=0,
            )

    bundle = make_context({"label": "x"})
    unit = object.__new__(loop._Unit)  # pyright: ignore[reportPrivateUsage]
    unit.toolset = ToolSet.of()
    unit.spec = AgentSpec(role="mid")
    unit.steps = ()
    unit.state = loop.UnitState(unit_id="u", phase="p", data=None, prior=CoreOutcome())
    unit.cur = loop._Cursor()  # pyright: ignore[reportPrivateUsage]
    unit.ctx = replace(bundle.ctx, llm=_ChatLlm())  # type: ignore[arg-type]

    asyncio.run(unit._pass1_step())  # pyright: ignore[reportPrivateUsage]

    tool_calls = unit.cur.messages[-1]["tool_calls"]
    assert tool_calls[0]["extra_content"] == extra
    assert "extra_content" not in tool_calls[1]
