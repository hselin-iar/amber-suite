from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest

from amber.core.contract import Evidence, FetchReceipt, Locator
from amber.core.fetch.gateway import FetchedPage, Hit, SearchResponse
from amber.core.fetch.receipts import ReceiptCheck
from amber.specialists.product_discovery.specialist import ProductDiscoverySpecialist
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context


@pytest.mark.asyncio
async def test_blocked_by_clause() -> None:
    task = {
        "item_id": "ITEM-SYN",
        "equipment_class": "ats",
        "spec_ref": {"document_id": DOC_A, "section": "26 36 00"},
        "reason": "LATE",
    }
    gateway, llm = Mock(), Mock()
    harness = make_context(task, texts={DOC_A: (SCOPE_A, "Substitutions are not permitted.")})
    ctx = replace(
        harness.ctx,
        specialist_id="product_discovery",
        tool="product_discovery.find_alternatives",
        fetch=gateway,
        llm=llm,
        request=harness.ctx.request.model_copy(update={"document_ids": [DOC_A]}),
    )
    envelope = await ProductDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
    assert envelope.status == "blocked", envelope.errors
    assert envelope.errors[0].code == "SUBSTITUTION_NOT_PERMITTED"
    (finding,) = envelope.findings
    assert finding.type == "product_discovery.substitution_clause"
    assert all(item.verified for item in envelope.evidence)
    assert not gateway.mock_calls
    llm.chat.assert_not_called()


@pytest.mark.asyncio
async def test_no_candidates() -> None:
    task = {
        "item_id": "ITEM-SYN",
        "equipment_class": "ats",
        "reason": "LATE",
        "requirement_set_id": "RS-SYN",
    }
    harness = make_context(task)
    ctx = replace(
        harness.ctx,
        specialist_id="product_discovery",
        tool="product_discovery.find_alternatives",
        request=harness.ctx.request.model_copy(update={"document_ids": []}),
    )
    envelope = await ProductDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
    assert envelope.status == "abstained"
    assert not envelope.findings
    assert not envelope.evidence


@pytest.mark.asyncio
async def test_resolve_product_verifies_supplied_datasheet() -> None:
    task: dict[str, object] = {
        "equipment_class": "ats",
        "mentions": [
            {
                "mention_id": "SYN-MENTION",
                "maker_text": "Synthetic Switch Works",
                "model_text": "SYN-A100",
                "source_ref": {
                    "document_id": DOC_A,
                    "locator": {"page": 1, "bbox": None},
                },
            },
        ],
        "datasheet_document_ids": [DOC_A],
    }
    harness = make_context(task, texts={DOC_A: (SCOPE_A, "Synthetic Switch Works SYN-A100")})
    ctx = replace(
        harness.ctx,
        specialist_id="product_discovery",
        tool="product_discovery.resolve_product",
        request=harness.ctx.request.model_copy(update={"document_ids": [DOC_A]}),
    )
    envelope = await ProductDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
    assert envelope.status == "complete", envelope.errors
    (finding,) = envelope.findings
    assert finding.payload["model_text"] == "SYN-A100"
    assert finding.payload["identity_status"] == "VERIFIED_USER_DOCUMENT"
    assert all(item.verified for item in envelope.evidence)


@pytest.mark.asyncio
@pytest.mark.parametrize("alternatives", [False, True])
async def test_product_pipeline_uses_verified_official_snapshot(
    monkeypatch: pytest.MonkeyPatch, alternatives: bool
) -> None:
    task: dict[str, object] = {
        "equipment_class": "ats",
        "mentions": [
            {
                "mention_id": "SYN-MENTION",
                "maker_text": "Synthetic Switch Works",
                "model_text": "SYN-A100",
                "source_ref": {"finding_id": "F-SYN"},
            }
        ],
    }
    if alternatives:
        task = {
            "equipment_class": "ats",
            "item_id": "ITEM-SYN",
            "requirement_set_id": "RS-SYN",
            "reason": "LATE",
            "requested_followups": ["LEAD_TIME", "SUPPLIERS"],
            "constraints": {
                "quantity": 2,
                "destination_region": {"country": "US", "iso_3166_2": "US-VA"},
            },
        }
    harness = make_context(
        task, texts={DOC_A: (SCOPE_A, "Manufacturer: Synthetic Switch Works Model: SYN-A100")}
    )
    url = "https://example.com/synthetic"
    receipt = FetchReceipt(
        receipt_id="SYN-RECEIPT",
        url=url,
        final_url=url,
        http_status=200,
        fetched_at=harness.clock.now(),
        content_hash="synthetic-hash",
        warc_record_id="SYN-WARC",
        provider="snapshot",
        terms_decision="allowed",
        liveness_checked_at=None,
    )
    provider = Mock(
        maker_domains=Mock(return_value=frozenset({"example.com"})),
        search_snapshot=AsyncMock(
            return_value=SearchResponse(
                query_hash="synthetic-query",
                provider="snapshot",
                result_count=1,
                hits=[
                    Hit(
                        hit_id="SYN-HIT", snapshot_page_id="SYN-PAGE", title="Unused title", url=url
                    )
                ],
            )
        ),
        fetch=AsyncMock(
            return_value=FetchedPage(
                receipt=receipt,
                document_id=DOC_A,
                content_type="text/html",
                page_count=1,
                links=[],
                robots="allowed",
            )
        ),
        check_receipt=Mock(return_value=ReceiptCheck(valid=True)),
    )
    original = harness.ctx.docs.cite

    def web_citation(
        _reader: object, doc: str, loc: Locator, quote: str, **_options: object
    ) -> Evidence:
        return original(doc, loc, quote).model_copy(
            update={"fetch_receipt_id": receipt.receipt_id, "url": url}
        )

    monkeypatch.setattr(type(harness.ctx.docs), "cite", web_citation)
    ctx = replace(
        harness.ctx,
        fetch=provider,
        specialist_id="product_discovery",
        tool="product_discovery.find_alternatives"
        if alternatives
        else "product_discovery.resolve_product",
        request=harness.ctx.request.model_copy(
            update={"snapshot_id": "SYN-SNAPSHOT", "document_ids": []}
        ),
    )
    result = await ProductDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
    assert result.status == ("partial" if alternatives else "complete"), result.errors
    if alternatives:
        assert {handoff.reason_code for handoff in result.handoff_requests} == {
            "PD-HO-1",
            "PD-HO-2",
            "PD-HO-3",
            "PD-HO-4",
        }
    (finding,) = result.findings
    assert finding.payload["identity_status"] == "VERIFIED_MAKER_DOMAIN"
    assert result.evidence[0].fetch_receipt_id == receipt.receipt_id
    provider.search_snapshot.assert_awaited_once_with(
        "ats datasheet", source_ids=None, max_results=10 if alternatives else 1
    )
