"""Private-mode integration tests for lead_time_prediction (DOC4 C13, DOC3 §P.11)."""

from __future__ import annotations

import socket
from dataclasses import replace
from pathlib import Path

import pytest

from amber.core.contract.registries import ErrorCode
from amber.core.llm import RecordingTransport, ReplayTransport, to_local_safe
from amber.core.llm.local_safe import lint as lint_local_safe
from amber.core.specialist import ProfileView, RulePackView
from amber.core.store import output_hash
from amber.specialists.lead_time.specialist import LeadTimeSpecialist
from tests.conftest import NetworkBlockedError
from tests.integration.lead_time.test_pipeline_model_replay import run_quote_check
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply

PRIVATE_FIXTURE = (
    Path(__file__).resolve().parents[3] / "fixtures/llm/lead_time/check_quote_private.json"
)
RULEPACK = Path("config/rulepacks/lead_time.yaml")

DEV_CASES = (
    (
        "dev_gen_12w",
        "generator_diesel",
        "generator_diesel",
        {"value": 2000, "unit": "kW"},
        "Delivery in 12 weeks from order to site.",
    ),
    (
        "dev_ups_16w",
        "ups_static",
        "ups_static",
        {"value": 1000, "unit": "kVA"},
        "Delivery in 16 weeks from order to site.",
    ),
    (
        "dev_gen_3mw",
        "generator_diesel",
        "generator_diesel",
        {"value": 3, "unit": "MW"},
        "Delivery in 20 weeks from order to site.",
    ),
    ("dev_ats_10w", "ats", "ats", None, "Delivery in 10 weeks from order to site."),
    (
        "dev_chiller_24w",
        "chiller",
        "chiller_air_cooled",
        {"value": 500, "unit": "ton_refrigeration"},
        "Delivery in 24 weeks from order to site.",
    ),
)


def _assert_network_blocked() -> None:
    with socket.socket() as sock, pytest.raises(NetworkBlockedError):
        sock.connect(("1.2.3.4", 443))


def _private_profile(profile: ProfileView) -> ProfileView:
    return profile.model_copy(
        update={
            "id": "private",
            "kind": "private",
            "location_policy": "LOCAL_ONLY",
            "web_mode": "OFFLINE_SNAPSHOT_ONLY",
        }
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "eq_class", "subclass", "rating", "line"), DEV_CASES)
async def test_lt_private_network_off_five_dev_cases_parity(
    name: str,
    eq_class: str,
    subclass: str,
    rating: dict[str, object] | None,
    line: str,
) -> None:
    _assert_network_blocked()
    item: dict[str, object] = {
        "item_id": f"SYN-{name}",
        "equipment_class": eq_class,
        "equipment_subclass": subclass,
        "quantity": 1,
        "quote_refs": [{"document_id": DOC_A}],
    }
    if rating is not None:
        item["rating"] = rating
    task = {
        "items": [item],
        "ship_to_region": {"country": "US", "postal_code": "20101"},
        "accept_default_milestones": True,
    }
    today = make_context(task).clock.today().isoformat()
    text = f"{line}\nValid until: {today}\nQuantity: 1\nTerms: DAP"
    rules = RulePackView.load(RULEPACK)
    rules = replace(rules, values={**rules.values, "quote_slip_default": 0.15})

    cloud_h = make_context(task, texts={DOC_A: (SCOPE_A, text)})
    cloud_ctx = replace(
        cloud_h.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.estimate_lead_time",
        rulepack=rules,
        request=cloud_h.ctx.request.model_copy(update={"document_ids": [DOC_A]}),
    )
    priv_h = make_context(task, texts={DOC_A: (SCOPE_A, text)})
    priv_ctx = replace(
        priv_h.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.estimate_lead_time",
        profile=_private_profile(priv_h.ctx.profile),
        rulepack=rules,
        request=priv_h.ctx.request.model_copy(update={"document_ids": [DOC_A]}),
    )
    spec = LeadTimeSpecialist()
    cloud_env = await spec.run(cloud_ctx.tool, cloud_ctx.request, cloud_ctx)
    priv_env = await spec.run(priv_ctx.tool, priv_ctx.request, priv_ctx)
    assert cloud_env.status == priv_env.status == "complete", priv_env.errors
    assert output_hash(cloud_env.findings[0]) == output_hash(priv_env.findings[0])


@pytest.mark.asyncio
async def test_lt_private_online_gives_egress_denied() -> None:
    _assert_network_blocked()
    task = {
        "item": {"item_id": "SYN-LT", "equipment_class": "generator_diesel", "quantity": 1},
        "quote_ref": {"document_id": DOC_A},
        "accept_default_milestones": True,
    }
    harness = make_context(task, texts={DOC_A: (SCOPE_A, "Estimated delivery: 12 weeks.")})
    ctx = replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.check_quote",
        profile=_private_profile(harness.ctx.profile),
        rulepack=RulePackView.load(RULEPACK),
        request=harness.ctx.request.model_copy(update={"mode": "ONLINE", "document_ids": [DOC_A]}),
    )
    env = await LeadTimeSpecialist().run(ctx.tool, ctx.request, ctx)
    assert env.status == "blocked"
    assert any(err.code == ErrorCode.EGRESS_DENIED for err in env.errors)
    assert not env.findings


@pytest.mark.asyncio
async def test_lt_private_two_step_replay_and_model_unavailable_no_cloud_fallback() -> None:
    _assert_network_blocked()
    spec = LeadTimeSpecialist()
    harness = make_context({})
    priv_ctx = replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.check_quote",
        profile=_private_profile(harness.ctx.profile),
    )
    toolset = spec.toolset(priv_ctx)
    assert "lt_extract_quote" in toolset
    for schema in toolset.specs():
        assert lint_local_safe(to_local_safe(schema["parameters"])) == []

    server = FakeOpenAIServer().script(
        Reply(content="The delivery duration is 12 weeks."),
        Reply(content='{"duration_quote":"12 weeks"}'),
    )
    recorder = RecordingTransport(server.transport())
    priv_task = {
        "item": {"item_id": "SYN-LT", "equipment_class": "generator_diesel", "quantity": 1},
        "quote_ref": {"document_id": DOC_A},
        "accept_default_milestones": True,
    }
    priv_h = make_context(
        priv_task,
        texts={DOC_A: (SCOPE_A, "Estimated delivery: 12 weeks from order to site.")},
        llm=gateway_over(recorder, "private"),
    )
    priv_run_ctx = replace(
        priv_h.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.check_quote",
        profile=_private_profile(priv_h.ctx.profile),
        rulepack=RulePackView.load(RULEPACK),
        request=priv_h.ctx.request.model_copy(update={"document_ids": [DOC_A]}),
    )
    priv_env = await spec.run(priv_run_ctx.tool, priv_run_ctx.request, priv_run_ctx)
    cloud_env = await run_quote_check(
        gateway_over(
            ReplayTransport.load(
                Path(__file__).resolve().parents[3] / "fixtures/llm/lead_time/check_quote.json"
            ),
            "cloud",
        )
    )
    assert priv_env.status == cloud_env.status, priv_env.errors
    assert (
        priv_env.findings[0].payload["normalized_days"]
        == cloud_env.findings[0].payload["normalized_days"]
        == 84
    )
    assert len(recorder.interactions) == 2

    if PRIVATE_FIXTURE.exists():
        rep = ReplayTransport.load(PRIVATE_FIXTURE)
        assert rep.remaining == 2
        rep_ctx = replace(priv_run_ctx, llm=gateway_over(rep, "private"))
        rep_env = await spec.run(rep_ctx.tool, rep_ctx.request, rep_ctx)
        assert rep_env.findings[0].payload["normalized_days"] == 84

    down_server = FakeOpenAIServer()
    down_server.down_hosts.add("llm:8080")
    down_ctx = replace(priv_run_ctx, llm=gateway_over(down_server.transport(), "private"))
    down_env = await spec.run(down_ctx.tool, down_ctx.request, down_ctx)
    assert down_env.status == "error"
    assert any(err.code == ErrorCode.MODEL_UNAVAILABLE for err in down_env.errors)
    assert not down_env.findings
    assert down_server.hosts == ["llm:8080"]
