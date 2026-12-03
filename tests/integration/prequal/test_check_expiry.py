from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import pytest

from amber.core.contract import DataClass, Locator
from amber.core.contract.tasks.prequal import (
    CriterionTemplate,
    EvidenceRank,
    ScreenCounts,
    ScreenResult,
    VendorScreenSummaryPayload,
)
from amber.core.store import EvidenceRepo, ScopeGuard, TraceBlobRepo, open_store, sqlite_url
from amber.core.store.schema import metadata
from amber.core.wiring import StoreHandle
from amber.specialists.prequal.pipeline import SavedCriterionEvaluation, StoredExpiryFacts
from amber.specialists.prequal.repo import PrequalRepo
from amber.specialists.prequal.rules.criteria import CriterionFacts, check_criterion
from amber.specialists.prequal.specialist import PrequalSpecialist
from tests.integration.toy.toy import DOC_A, SCOPE_A, SCOPE_B, make_context
from tests.unit.prequal.test_criteria import criterion


@pytest.mark.asyncio
async def test_check_expiry_reuses_scoped_facts_without_model_calls(tmp_path: Path) -> None:
    task = {
        "result_ids": ["SYN-PREVIOUS", "SYN-OUTSIDE"],
        "as_of_date": "2026-12-03",
        "milestones": [{"label": "mobilisation", "date": "2026-12-07"}],
    }
    harness = make_context(task, texts={DOC_A: (SCOPE_A, "Policy expires 2026-11-30.")})
    document = harness.ctx.docs.cite(DOC_A, Locator(page=1, bbox=None), "2026-11-30")
    evidence = document.model_copy(update={"document_id": None, "locator": None, "verified": True})
    rule = criterion(CriterionTemplate.insurance_dates, operator="not_expired_on")
    facts = CriterionFacts(
        as_of=date(2026, 11, 28),
        expires_on=date(2026, 11, 30),
        evidence_rank=EvidenceRank.issuing_authority,
        evidence_ids=(evidence.evidence_id,),
    )
    saved = StoredExpiryFacts(
        evaluations=(
            SavedCriterionEvaluation(
                criterion=rule, facts=facts, previous=check_criterion(rule, facts)
            ),
        )
    )
    screen = VendorScreenSummaryPayload(
        company_id="SYN-VENDOR",
        criteria_set_id=rule.criteria_set_id,
        screen_result=ScreenResult.criteria_met,
        counts=ScreenCounts(met=1),
        valid_until=facts.expires_on,
        criteria_set_hash="sha256:" + "a" * 64,
    )
    store = await open_store(sqlite_url(tmp_path / "expiry.db"))
    llm = Mock()
    try:
        guard = ScopeGuard.for_run([SCOPE_A, SCOPE_B], harness.ctx.access)
        await EvidenceRepo(store).add(guard, SCOPE_A, [evidence])
        blobs = TraceBlobRepo(store, harness.clock)
        repo = PrequalRepo(store, guard, tables=metadata.tables, blobs=blobs)
        for scope, result_id in ((SCOPE_A, "SYN-PREVIOUS"), (SCOPE_B, "SYN-OUTSIDE")):
            ref = await blobs.put(
                guard,
                saved.model_dump_json().encode(),
                scope_id=scope,
                data_class=DataClass.VENDOR_CONFIDENTIAL,
            )
            await repo.save_vendor_screen(
                screen, result_id, ref.ref, scope_id=scope, created_at=harness.clock.now()
            )
        ctx = replace(
            harness.ctx,
            specialist_id="vendor_prequalification",
            tool="prequal.check_expiry",
            llm=llm,
            scope_ids=frozenset({SCOPE_A}),
            store=StoreHandle(store, guard.narrow([SCOPE_A]), SCOPE_A),
            request=harness.ctx.request.model_copy(update={"document_ids": [DOC_A]}),
        )
        specialist = PrequalSpecialist()
        result = await specialist.run(ctx.tool, ctx.request, ctx)
        outside = replace(
            ctx,
            request=ctx.request.model_copy(
                update={"task": {**task, "result_ids": ["SYN-OUTSIDE"]}}
            ),
        )
        outside_result = await specialist.run(outside.tool, outside.request, outside)
    finally:
        await store.stop()
        store.close()
    assert not result.errors
    assert len(result.findings) == 3
    by_type = {item.type: item for item in result.findings}
    assert by_type["criterion_result"].payload["criterion_status"] == "not_met"
    assert by_type["vendor_screen_summary"].payload["screen_result"] == "criterion_failed"
    assert by_type["expiry_before_milestone"].payload["milestone_label"] == "mobilisation"
    assert not outside_result.findings
    assert not outside_result.evidence
    llm.chat.assert_not_called()
