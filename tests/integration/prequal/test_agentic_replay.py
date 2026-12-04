"""Agentic replay, per-vendor isolation, build_criteria_set, and PQ-11 tests (DOC4 C8)."""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from amber.core.agent import BudgetHandle, budget_for
from amber.core.contract.registries import ErrorCode, OpenItemReason
from amber.core.contract.tasks.prequal import CriterionTemplate, TradeScope
from amber.core.llm import RecordingTransport, ReplayTransport
from amber.core.specialist import BudgetCaps
from amber.core.store import ScopeGuard, ScopeViolation, open_store, sqlite_url
from amber.core.store.schema import metadata
from amber.core.wiring import StoreHandle
from amber.specialists.prequal.models import CriteriaSet
from amber.specialists.prequal.repo import PolicyBlocked, PrequalRepo
from amber.specialists.prequal.specialist import PrequalSpecialist
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import DOC_A, DOC_B, SCOPE_A, SCOPE_B, FakeDocs, make_context
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply
from tests.unit.prequal.test_criteria import criterion

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "llm" / "prequal"
DOC_POL = "DOC-POL"
SCOPE_PKG = "SCOPE-PKG"


@pytest.mark.asyncio
async def test_build_criteria_set_and_pq11_refusal_after_first_read(tmp_path: Path) -> None:
    policy_text = "Section 00 21 13\nMinimum General Liability each occurrence USD 1,000,000."
    task = {
        "policy_document_ids": [DOC_POL],
        "package_value_usd": "2000000",
        "trade_scope": {"work_states": ["VA"]},
        "policy_profile_id": "prequal_default_us",
        "override_thresholds": {"insurance.gl_each_occurrence_usd": "1000000"},
    }
    texts = {DOC_POL: (SCOPE_PKG, policy_text), DOC_A: (SCOPE_PKG, "")}
    harness = make_context(task, texts=texts)
    store = await open_store(sqlite_url(tmp_path / "pq_build.db"))
    try:
        scopes = frozenset({SCOPE_PKG})
        guard = ScopeGuard.for_run(
            scopes, harness.ctx.access.model_copy(update={"price_view": False})
        )
        ctx = replace(
            harness.ctx,
            specialist_id="vendor_prequalification",
            tool="prequal.build_criteria_set",
            docs=FakeDocs(scopes, texts),
            scope_ids=scopes,
            store=StoreHandle(store, guard, SCOPE_PKG),
            request=harness.ctx.request.model_copy(
                update={"package_id": "PKG-PQ11", "document_ids": [DOC_POL]}
            ),
        )
        spec = PrequalSpecialist()
        env = await spec.run(ctx.tool, ctx.request, ctx)
        assert env.status == "complete", env.errors
        built = [f for f in env.findings if f.type == "criteria_set_built"]
        assert built
        cs_id = built[0].payload["criteria_set_id"]
        cs_hash = built[0].payload["criteria_set_hash"]

        # Read once via assess_vendors -> sets first_vendor_read_at (PQ-11)
        cert_text = (
            "Certificate of Liability Insurance\nACORD 25 (2016/03)\n"
            "Insured: Synthetic Co A\nPolicy expiration: 2027-01-31\n"
        )
        assess_task = {
            "criteria_set_id": cs_id,
            "criteria_set_hash": cs_hash,
            "as_of_date": "2026-12-01",
            "vendors": [
                {"company_id": "VEN-A", "legal_name": "Synthetic Co A", "document_ids": [DOC_A]}
            ],
        }
        a_texts = {DOC_POL: (SCOPE_PKG, policy_text), DOC_A: (SCOPE_PKG, cert_text)}
        a_harness = make_context(assess_task, texts=a_texts)
        a_ctx = replace(
            a_harness.ctx,
            specialist_id="vendor_prequalification",
            tool="prequal.assess_vendors",
            docs=FakeDocs(scopes, a_texts),
            scope_ids=scopes,
            store=StoreHandle(store, guard, SCOPE_PKG),
            request=a_harness.ctx.request.model_copy(
                update={"package_id": "PKG-PQ11", "document_ids": [DOC_POL, DOC_A]}
            ),
        )
        await spec.run(a_ctx.tool, a_ctx.request, a_ctx)

        # Attempting to edit/save same criteria_set_id after first vendor read is blocked (PQ-11).
        repo = PrequalRepo(store, guard, tables=metadata.tables)
        frozen = repo.get_frozen_criteria_set(cs_id, scope_id=SCOPE_PKG)
        assert frozen.first_vendor_read_at is not None
        modified = frozen.model_copy(
            update={
                "frozen_at": None,
                "hash": None,
                "first_vendor_read_at": None,
                "package_value_usd": Decimal(999),
            }
        )
        with pytest.raises(PolicyBlocked, match="after first vendor read"):
            await repo.save_criteria_set(
                modified, scope_id=SCOPE_PKG, created_at=harness.clock.now()
            )
    finally:
        await store.stop()
        store.close()


def _two_vendor_setup() -> tuple[CriteriaSet, dict[str, tuple[str, str]], dict[str, object]]:
    rule = criterion(
        CriterionTemplate.insurance_dates, operator="not_expired_on", unit="date", threshold=None
    )
    criteria = CriteriaSet(
        criteria_set_id=rule.criteria_set_id,
        package_id="PKG-ISO",
        version=1,
        policy_profile_id="prequal_default_us",
        policy_profile_hash="sha256:fixture",
        jurisdiction_profile_id="test",
        work_states=("VA",),
        package_value_usd=None,
        naics_code=None,
        trade_scope=TradeScope(work_states=["VA"]),
        criteria=(rule,),
        source_document_hashes={},
        restricted_templates={},
        frozen_at=None,
        hash=None,
        created_by_result_id="SYN-CRITERIA",
    )
    docs = {
        DOC_A: (
            SCOPE_A,
            "Certificate of Liability Insurance\nACORD 25 (2016/03)\n"
            "Insured: Vendor Alpha Corp\nPolicy expiration: 2027-01-31\n",
        ),
        DOC_B: (
            SCOPE_B,
            "Certificate of Liability Insurance\nACORD 25 (2016/03)\n"
            "Insured: Vendor Beta Corp\nPolicy expiration: 2027-02-28\n",
        ),
    }
    return criteria, docs, {}


@pytest.mark.asyncio
async def test_pq_per_vendor_isolation_and_agentic_replay_with_budget_exhaustion(
    tmp_path: Path,
) -> None:
    criteria, docs, _ = _two_vendor_setup()
    from amber.specialists.prequal.domain.criteria_hash import criteria_set_hash

    digest = criteria_set_hash(criteria)
    task = {
        "criteria_set_id": criteria.criteria_set_id,
        "criteria_set_hash": digest,
        "as_of_date": "2026-12-01",
        "vendors": [
            {"company_id": "VEN-A", "legal_name": "Vendor Alpha Corp", "document_ids": [DOC_A]},
            {"company_id": "VEN-B", "legal_name": "Vendor Beta Corp", "document_ids": [DOC_B]},
        ],
    }
    harness = make_context(task, mode="agentic", texts=docs)
    caps = BudgetCaps(tools=10, tokens=40_000, wall_ms=60_000)
    profile = harness.ctx.profile.model_copy(
        update={
            "max_budgets": {"small": caps, "medium": caps, "large": caps},
            "max_parallel_units": 3,
        }
    )
    store = await open_store(sqlite_url(tmp_path / "pq_iso.db"))
    try:
        scopes = frozenset({SCOPE_PKG, SCOPE_A, SCOPE_B})
        guard = ScopeGuard.for_run(
            scopes, harness.ctx.access.model_copy(update={"price_view": False})
        )
        repo = PrequalRepo(store, guard, tables=metadata.tables)
        now = harness.clock.now()
        await repo.save_criteria_set(criteria, scope_id=SCOPE_PKG, created_at=now)
        await repo.freeze_criteria_set(criteria.criteria_set_id, digest, scope_id=SCOPE_PKG, at=now)

        replay = ReplayTransport.load(FIXTURES / "agentic_assess_vendors.json")
        ctx = replace(
            harness.ctx,
            specialist_id="vendor_prequalification",
            tool="prequal.assess_vendors",
            size="small",
            mode="agentic",
            llm=gateway_over(replay, "cloud"),
            scope_ids=scopes,
            profile=profile,
            budget=BudgetHandle(budget_for("small", profile.max_budgets), clock=harness.clock),
            store=StoreHandle(store, guard, SCOPE_PKG),
            request=harness.ctx.request.model_copy(
                update={"package_id": criteria.package_id, "document_ids": [DOC_A, DOC_B]}
            ),
        )
        spec = PrequalSpecialist()
        plan = spec.plan_core(ctx)
        assert plan.units is not None
        assert len(plan.units) == 2
        unit_a, unit_b = plan.units
        assert unit_a.unit_id == "VEN-A"
        assert SCOPE_B not in unit_a.scope_ids
        assert unit_b.unit_id == "VEN-B"
        assert SCOPE_A not in unit_b.scope_ids

        env = await spec.run(ctx.tool, ctx.request, ctx)
        assert replay.remaining == 0
        assert env.status == "complete", env.errors
        summaries = [f for f in env.findings if f.type == "vendor_screen_summary"]
        assert {s.payload["company_id"] for s in summaries} == {"VEN-A", "VEN-B"}

        # Cross-vendor read inside narrowed scope fails closed (ScopeViolation).
        narrow_docs = harness.ctx.docs
        narrowed = ScopeGuard.for_run(
            unit_a.scope_ids, harness.ctx.access.model_copy(update={"price_view": False})
        )
        with pytest.raises(ScopeViolation):
            narrowed.check(SCOPE_B)
        assert narrow_docs.document(DOC_B).scope_id == SCOPE_B

        # Budget exhaustion in agentic mode -> partial/abstained + BUDGET_EXHAUSTED + open item.
        budget_replay = ReplayTransport.load(FIXTURES / "agentic_budget.json")
        low_caps = BudgetCaps(tools=1, tokens=40_000, wall_ms=60_000)
        low_prof = profile.model_copy(
            update={"max_budgets": {"small": low_caps, "medium": low_caps, "large": low_caps}}
        )
        b_ctx = replace(
            ctx,
            llm=gateway_over(budget_replay, "cloud"),
            profile=low_prof,
            budget=BudgetHandle(budget_for("small", low_prof.max_budgets), clock=harness.clock),
        )
        b_env = await spec.run(b_ctx.tool, b_ctx.request, b_ctx)
        assert b_env.status in {"partial", "abstained"}
        assert any(err.code == ErrorCode.BUDGET_EXHAUSTED for err in b_env.errors)
        assert any(
            oi.reason_code == OpenItemReason.EVIDENCE_INSUFFICIENT and not oi.blocking
            for oi in b_env.open_items
        )
    finally:
        await store.stop()
        store.close()


async def _record() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    criteria, docs, _ = _two_vendor_setup()
    from amber.specialists.prequal.domain.criteria_hash import criteria_set_hash

    digest = criteria_set_hash(criteria)
    task = {
        "criteria_set_id": criteria.criteria_set_id,
        "criteria_set_hash": digest,
        "as_of_date": "2026-12-01",
        "vendors": [
            {"company_id": "VEN-A", "legal_name": "Vendor Alpha Corp", "document_ids": [DOC_A]},
            {"company_id": "VEN-B", "legal_name": "Vendor Beta Corp", "document_ids": [DOC_B]},
        ],
    }
    harness = make_context(task, mode="agentic", texts=docs)
    caps = BudgetCaps(tools=10, tokens=40_000, wall_ms=60_000)
    profile = harness.ctx.profile.model_copy(
        update={
            "max_budgets": {"small": caps, "medium": caps, "large": caps},
            "max_parallel_units": 3,
        }
    )

    tmp_db = Path("agentic_rec_tmp.db")
    store = await open_store(sqlite_url(tmp_db))
    try:
        scopes = frozenset({SCOPE_PKG, SCOPE_A, SCOPE_B})
        guard = ScopeGuard.for_run(
            scopes, harness.ctx.access.model_copy(update={"price_view": False})
        )
        repo = PrequalRepo(store, guard, tables=metadata.tables)
        now = harness.clock.now()
        await repo.save_criteria_set(criteria, scope_id=SCOPE_PKG, created_at=now)
        await repo.freeze_criteria_set(criteria.criteria_set_id, digest, scope_id=SCOPE_PKG, at=now)

        server = (
            FakeOpenAIServer()
            .script(
                Reply(
                    tool_calls=(
                        (
                            "c1",
                            "get_criteria_set",
                            json.dumps({"criteria_set_id": criteria.criteria_set_id}),
                        ),
                    )
                )
            )
            .script(Reply(content="Verified vendor Alpha insurance date evidence."))
            .script(
                Reply(
                    tool_calls=(
                        (
                            "c2",
                            "get_criteria_set",
                            json.dumps({"criteria_set_id": criteria.criteria_set_id}),
                        ),
                    )
                )
            )
            .script(Reply(content="Verified vendor Beta insurance date evidence."))
        )
        rec = RecordingTransport(server.transport())
        ctx = replace(
            harness.ctx,
            specialist_id="vendor_prequalification",
            tool="prequal.assess_vendors",
            size="small",
            mode="agentic",
            llm=gateway_over(rec, "cloud"),
            scope_ids=scopes,
            profile=profile,
            budget=BudgetHandle(budget_for("small", profile.max_budgets), clock=harness.clock),
            store=StoreHandle(store, guard, SCOPE_PKG),
            request=harness.ctx.request.model_copy(
                update={"package_id": criteria.package_id, "document_ids": [DOC_A, DOC_B]}
            ),
        )
        spec = PrequalSpecialist()
        env = await spec.run(ctx.tool, ctx.request, ctx)
        assert env.status == "complete", env.errors
        rec.save(
            FIXTURES / "agentic_assess_vendors.json", specialist="prequal", name="assess_vendors"
        )

        b_server = (
            FakeOpenAIServer()
            .script(
                Reply(
                    tool_calls=(("b1", "read_page", json.dumps({"document_id": DOC_A, "page": 1})),)
                )
            )
            .script(
                Reply(
                    tool_calls=(("b2", "read_page", json.dumps({"document_id": DOC_B, "page": 1})),)
                )
            )
        )
        b_rec = RecordingTransport(b_server.transport())
        low_caps = BudgetCaps(tools=1, tokens=40_000, wall_ms=60_000)
        low_prof = profile.model_copy(
            update={"max_budgets": {"small": low_caps, "medium": low_caps, "large": low_caps}}
        )
        b_ctx = replace(
            ctx,
            llm=gateway_over(b_rec, "cloud"),
            profile=low_prof,
            budget=BudgetHandle(budget_for("small", low_prof.max_budgets), clock=harness.clock),
        )
        await spec.run(b_ctx.tool, b_ctx.request, b_ctx)
        b_rec.save(FIXTURES / "agentic_budget.json", specialist="prequal", name="budget")
    finally:
        await store.stop()
        store.close()
        if tmp_db.exists():
            tmp_db.unlink()


if __name__ == "__main__" and sys.argv[1:] == ["--record"]:
    asyncio.run(_record())
