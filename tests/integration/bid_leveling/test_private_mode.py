"""Private-mode integration tests for bid_leveling (DOC4 B10, DOC3 §P.4 & §P.11).

Verifies:
- local-safe schemas in schemas/local/bid_leveling_*.json lint cleanly;
- RecordTermLocalArgs flattens fields_json and parses back to TERM_FIELD_MODELS;
- two-step extract-then-format through LLMGateway under private profile uses zero sockets;
- LOCAL_ONLY / private profile refuses ONLINE mode and fails closed on MODEL_UNAVAILABLE.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import socket
from pathlib import Path

import pytest

from amber.core.agent.loop import AgentLoop, register_agentic_runner
from amber.core.contract.registries import ErrorCode
from amber.core.llm import local_safe
from amber.core.llm.two_step import FORMAT_EXTRA_BODY_LOCAL
from amber.core.specialist import BudgetCaps, ProfileView
from amber.specialists.bid_leveling import BidLevelingSpecialist
from amber.specialists.bid_leveling.prompts import (
    BID_LEVELING_PROMPTS,
    BL_LOCAL_MODELS,
    RecordTermLocalArgs,
    bid_leveling_local_schemas,
    parse_local_record_term,
    write_local_schemas,
)
from tests.conftest import NetworkBlockedError
from tests.integration.bid_leveling.replays import make_harness, syn_p1_docs, syn_p1_task
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply
from tests.unit.llm.helpers import FakeCtx, make_gateway, standard_models

SCHEMAS_LOCAL = Path(__file__).resolve().parents[3] / "schemas" / "local"

LOCAL_PROMPTS = (
    "bl_format",
    "bl_baseline_local",
    "bl_structure_local",
    "bl_lines_local",
    "bl_clauses_local",
    "bl_terms_local",
    "bl_mapping_local",
    "bl_plug_local",
    "bl_question_local",
)


def _private_profile() -> ProfileView:
    caps = BudgetCaps(tools=100, tokens=200_000, wall_ms=200_000)
    return ProfileView(
        id="private",
        hash="b" * 64,
        kind="private",
        version=1,
        location_policy="LOCAL_ONLY",
        web_mode="OFFLINE_SNAPSHOT_ONLY",
        max_budgets={"small": caps, "medium": caps, "large": caps},
        handoff_gate="operator",
        max_parallel_units=2,
    )


def _assert_network_blocked() -> None:
    s = socket.socket()
    try:
        with pytest.raises(NetworkBlockedError):
            s.connect(("1.2.3.4", 443))
    finally:
        s.close()


def test_local_prompts_and_schemas_pass_local_safe_lint() -> None:
    for pid in LOCAL_PROMPTS:
        p = BID_LEVELING_PROMPTS.get(pid)
        assert p.version == 1
        assert "Never" in p.text

    assert write_local_schemas(check=True) == []
    assert sorted(p.name for p in SCHEMAS_LOCAL.glob("bid_leveling_*.json")) == sorted(
        f"{k}.json" for k in BL_LOCAL_MODELS
    )
    generated = bid_leveling_local_schemas()
    for schema_name in BL_LOCAL_MODELS:
        path = SCHEMAS_LOCAL / f"{schema_name}.json"
        assert path.is_file(), f"missing {path}"
        loaded = json.loads(path.read_text(encoding="utf-8"))
        assert loaded == generated[schema_name]
        assert "confidence" not in loaded.get("properties", {})
        assert local_safe.lint(loaded) == []

    local_term = RecordTermLocalArgs(
        bidder_id="BID-A",
        taxonomy_code="C-ESC",
        polarity="conditional",
        fields_json=json.dumps({"series_id": "WPU11", "cap_pct": "0.10"}),
        clause_ids=["CL-1"],
        agreement="0.75",
        evidence_ids=["EV-1"],
    )
    lifted = parse_local_record_term(local_term)
    assert lifted.taxonomy_code == "C-ESC"
    assert lifted.fields["series_id"] == "WPU11"
    assert str(lifted.agreement) == "0.75"


def test_two_step_format_and_private_offline_gateway() -> None:
    _assert_network_blocked()
    server = FakeOpenAIServer()
    server.script(
        Reply(
            content=(
                "Clause CL-1 states escalation per WPU11 with 10% cap, evidence EV-1, "
                "polarity unfavorable."
            )
        ),
        Reply(
            content=json.dumps(
                {
                    "bidder_id": "BID-A",
                    "taxonomy_code": "C-ESC",
                    "polarity": "conditional",
                    "fields_json": json.dumps({"series_id": "WPU11", "cap_pct": "0.10"}),
                    "clause_ids": ["CL-1"],
                    "category_tag": None,
                    "evidence_ids": ["EV-1"],
                }
            )
        ),
    )
    gateway, _guard = make_gateway(standard_models(), "private", server)
    res = asyncio.run(
        gateway.chat(
            "strong",
            [{"role": "user", "content": "Extract commercial escalation term for BID-A."}],
            response_schema=RecordTermLocalArgs,
            ctx=FakeCtx(specialist_id="bid_leveling"),
        )
    )
    assert res.two_step is True
    assert res.location == "LOCAL"
    assert server.hosts == ["llm:8080", "llm:8080"]
    assert len(server.requests) == 2
    assert "response_format" not in server.requests[0]
    assert server.requests[1].get("chat_template_kwargs") == dict(
        FORMAT_EXTRA_BODY_LOCAL["chat_template_kwargs"]
    )
    parsed_model = RecordTermLocalArgs.model_validate(res.parsed)
    term_args = parse_local_record_term(parsed_model)
    assert term_args.fields["cap_pct"] == "0.10"


def test_private_policy_and_model_unavailable_releases_zero_findings() -> None:
    _assert_network_blocked()
    register_agentic_runner(AgentLoop)
    task, doc_ids, scopes = syn_p1_task()
    docs = syn_p1_docs()

    # 1) ONLINE mode is rejected on private profile
    h_online = make_harness(
        tool="bid_leveling.level_bids",
        task=task,
        doc_ids=doc_ids,
        docs=docs,
        scope_ids=scopes,
        mode="pipeline",
        llm=None,
    )
    req_online = h_online.ctx.request.model_copy(update={"mode": "ONLINE"})
    ctx_online = dataclasses.replace(
        h_online.ctx,
        request=req_online,
        profile=_private_profile(),
    )
    env_online = asyncio.run(
        BidLevelingSpecialist().run("bid_leveling.level_bids", ctx_online.request, ctx_online)
    )
    assert env_online.status == "blocked"
    assert env_online.findings == []

    # 2) LOCAL down -> MODEL_UNAVAILABLE and releases zero findings (never sends to cloud)
    server = FakeOpenAIServer()
    server.down_hosts.add("llm:8080")
    gateway, _guard = make_gateway(standard_models(), "private", server)
    h_down = make_harness(
        tool="bid_leveling.build_scope_baseline",
        task={
            "package_id": "PKG-PRIV",
            "scope_document_ids": ["DOC-SPEC"],
        },
        doc_ids=["DOC-SPEC"],
        docs=docs,
        scope_ids=frozenset({"SCOPE-PKG"}),
        mode="agentic",
        llm=gateway,
    )
    ctx_down = dataclasses.replace(h_down.ctx, profile=_private_profile())
    env_down = asyncio.run(
        BidLevelingSpecialist().run("bid_leveling.build_scope_baseline", ctx_down.request, ctx_down)
    )
    assert env_down.findings == []
    assert any(e.code == ErrorCode.MODEL_UNAVAILABLE for e in env_down.errors), env_down.errors
    assert server.hosts == ["llm:8080"]
