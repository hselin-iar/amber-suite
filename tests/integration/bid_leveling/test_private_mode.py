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
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from amber.core.agent.loop import AgentLoop, register_agentic_runner
from amber.core.contract import Finding
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.deployment import (
    EvalCaseResult,
    EvalHardwareProfile,
    EvalItemResult,
    EvalModelEntryView,
    EvalRunManifest,
    LatencySample,
)
from amber.core.llm import local_safe
from amber.core.llm.two_step import FORMAT_EXTRA_BODY_LOCAL
from amber.core.specialist import BudgetCaps, ProfileView
from amber.core.wiring import CONFIG_ROOT
from amber.deployment.compare import EvalRun, outcome_digest, parity_rules
from amber.deployment.config import load_rulepack
from amber.deployment.steps.compare_runs import compute as compare_runs_compute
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


def test_bl_compare_runs_parity_keeps_de1_to_de4_zero() -> None:
    """B10 (`DOC4-trackB.md`): align cloud vs private `bid_leveling` runs through
    `deployment.compare_runs` on `subject_key`, ensuring dangerous errors (DE-1..DE-4) do not
    rise in private mode."""
    task, doc_ids, scopes = syn_p1_task()
    docs = syn_p1_docs()
    h_cloud = make_harness(
        tool="bid_leveling.level_bids",
        task=task,
        doc_ids=doc_ids,
        docs=docs,
        scope_ids=scopes,
        mode="pipeline",
        llm=None,
    )
    h_priv = make_harness(
        tool="bid_leveling.level_bids",
        task=task,
        doc_ids=doc_ids,
        docs=docs,
        scope_ids=scopes,
        mode="pipeline",
        llm=None,
    )
    priv_ctx = dataclasses.replace(h_priv.ctx, profile=_private_profile())
    spec = BidLevelingSpecialist()
    env_cloud = asyncio.run(spec.run("bid_leveling.level_bids", h_cloud.ctx.request, h_cloud.ctx))
    env_priv = asyncio.run(spec.run("bid_leveling.level_bids", priv_ctx.request, priv_ctx))
    assert env_cloud.status == env_priv.status
    assert env_cloud.findings
    assert env_priv.findings
    assert not any(f.type == "bid_leveling.document_text_instruction" for f in env_priv.findings)

    def _items(env_findings: Sequence[Finding]) -> list[EvalItemResult]:
        return [
            EvalItemResult(
                subject_key=f.subject_key,
                finding_type=f.type,
                severity=f.severity,
                outcome_digest=outcome_digest(f),
                correct=True,
                dangerous_error=False,
                claims_total=len(f.evidence_ids),
                claims_first_pass_verified=len(f.evidence_ids),
            )
            for f in env_findings
        ]

    case_set_hash = "sha256:" + "a" * 64
    prof_cloud = "sha256:" + "1" * 64
    prof_priv = "sha256:" + "2" * 64
    latency = LatencySample(per_llm_call_ms=[10], specialist_run_ms=40, end_to_end_ms=50)
    base_cases = tuple(
        EvalCaseResult(
            eval_run_id="EVAL-BL-CLOUD",
            case_id="SYN-BL-P1",
            specialist="bid_leveling",
            repeat=r,
            case_answerable=True,
            status=env_cloud.status,
            abstained=False,
            run_id=f"RUN-BL-C-{r}",
            correlation_id=f"COR-BL-C-{r}",
            profile_hash=prof_cloud,
            prompt_version="bl_level@v1",
            rule_pack_version="bl-0.1.0",
            mode="pipeline",
            items=_items(env_cloud.findings),
            latency=latency,
        )
        for r in (1, 2, 3)
    )
    cand_cases = tuple(
        EvalCaseResult(
            eval_run_id="EVAL-BL-PRIV",
            case_id="SYN-BL-P1",
            specialist="bid_leveling",
            repeat=r,
            case_answerable=True,
            status=env_priv.status,
            abstained=False,
            run_id=f"RUN-BL-P-{r}",
            correlation_id=f"COR-BL-P-{r}",
            profile_hash=prof_priv,
            prompt_version="bl_level_local@v1",
            rule_pack_version="bl-0.1.0",
            mode="pipeline",
            items=_items(env_priv.findings),
            latency=latency,
        )
        for r in (1, 2, 3)
    )
    now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    cloud_models = [
        EvalModelEntryView(
            alias="mid",
            location="CLOUD",
            provider="openai_compat",
            model_id="syn-cloud-mid",
            weights_sha256=None,
            quant=None,
        )
    ]
    priv_models = [
        EvalModelEntryView(
            alias="mid",
            location="LOCAL",
            provider="llamacpp",
            model_id="syn-priv-mid",
            weights_sha256="sha256:" + "d" * 64,
            quant="Q4_K_M",
        )
    ]
    base_run = EvalRun(
        manifest=EvalRunManifest(
            eval_run_id="EVAL-BL-CLOUD",
            case_set_hash=case_set_hash,
            protocol_hash=None,
            profile_hash=prof_cloud,
            models=cloud_models,
            hardware=None,
            n_cases=1,
            repeats=3,
            specialists=["bid_leveling"],
            created_at=now,
        ),
        cases=base_cases,
        manifest_sha256="sha256:" + "b" * 64,
        cases_sha256="sha256:" + "b" * 64,
    )
    cand_run = EvalRun(
        manifest=EvalRunManifest(
            eval_run_id="EVAL-BL-PRIV",
            case_set_hash=case_set_hash,
            protocol_hash=None,
            profile_hash=prof_priv,
            models=priv_models,
            hardware=EvalHardwareProfile(gpu="SYN-GPU", vram_mb=24576),
            n_cases=1,
            repeats=3,
            specialists=["bid_leveling"],
            created_at=now,
        ),
        cases=cand_cases,
        manifest_sha256="sha256:" + "c" * 64,
        cases_sha256="sha256:" + "c" * 64,
    )
    rules = parity_rules(load_rulepack(CONFIG_ROOT / "rulepacks" / "deployment.yaml"))
    comp = compare_runs_compute(
        base_run,
        cand_run,
        case_set_hash=case_set_hash,
        comparison_kind="cloud_vs_private",
        specialists=["bid_leveling"],
        latency_scopes=["per_specialist_run"],
        resamples=200,
        rules=rules,
    )
    assert len(comp.aligned["bid_leveling"]) == len(env_cloud.findings)
    assert comp.flags is not None
    assert comp.flags.pd20_specialists == []
    assert comp.flags.gaps == []
