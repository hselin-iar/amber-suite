from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from amber.core.contract import FetchReceipt
from amber.core.fetch.gateway import FetchedPage, FetchGateway
from amber.core.specialist import RulePackView
from amber.core.store import EvidenceRowRepo, ScopeGuard, open_store, sqlite_url
from amber.core.wiring import StoreHandle
from amber.specialists.lead_time.adapters.sources_registry import load_sources_registry
from amber.specialists.lead_time.specialist import LeadTimeSpecialist
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context


@pytest.mark.asyncio
@pytest.mark.parametrize("matching_snapshot", [True, False])
async def test_refresh_uses_only_the_requested_snapshot(
    matching_snapshot: bool, tmp_path: Path
) -> None:
    source = load_sources_registry(Path("config/sources.yaml"))[0]
    assert source.url is not None
    snapshot_id = "SYN-TEST-SNAPSHOT"
    text = "Distribution transformer lead times increased to 12 to 30 months in 2023."
    task = {
        "class_key": "distribution_transformer|single|standard|unknown|unknown",
        "force_refetch": True,
    }
    harness = make_context(task, texts={DOC_A: (SCOPE_A, text)})
    fetch = Mock(spec=FetchGateway)
    fetch.snapshot_id = snapshot_id if matching_snapshot else "a-different-snapshot"
    fetch.fetch_snapshot_source.return_value = FetchedPage(
        receipt=FetchReceipt(
            receipt_id="SYN-RECEIPT",
            url=source.url,
            final_url=source.url,
            http_status=200,
            fetched_at=harness.clock.now(),
            content_hash="SYN-HASH",
            warc_record_id="SYN-WARC",
            provider="snapshot",
            terms_decision="allowed",
            liveness_checked_at=None,
        ),
        document_id=DOC_A,
        content_type="text/plain",
        page_count=1,
        links=[],
        robots="allowed",
    )
    ctx = replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.refresh_evidence",
        request=harness.ctx.request.model_copy(
            update={"snapshot_id": snapshot_id, "document_ids": [DOC_A]}
        ),
        rulepack=RulePackView.load(Path("config/rulepacks/lead_time.yaml")),
        fetch=fetch,
    )
    store = await open_store(sqlite_url(tmp_path / "refresh.db"))
    try:
        guard = ScopeGuard.for_run(ctx.scope_ids, ctx.access)
        ctx = replace(ctx, store=StoreHandle(store=store, guard=guard, write_scope=SCOPE_A))
        specialist = LeadTimeSpecialist()
        result = await specialist.run(ctx.tool, ctx.request, ctx)
        if matching_snapshot:
            retry = await specialist.run(ctx.tool, ctx.request, ctx)
            assert retry.status == result.status
        persisted = EvidenceRowRepo(store).by_class("other")
    finally:
        await store.stop()
        store.close()
    if not matching_snapshot:
        assert result.status == "abstained"
        assert result.errors[0].code == "OFFLINE_NO_SNAPSHOT"
        fetch.fetch_snapshot_source.assert_not_called()
        return
    assert not result.errors
    (finding,) = result.findings
    assert finding.payload["snapshot_id"] == snapshot_id
    assert finding.payload["force_refetch_ignored"]
    assert len(finding.payload["rows_kept"]) == 1
    assert [row.row_id for row in persisted] == finding.payload["rows_kept"]
    assert all(item.verified for item in result.evidence)
