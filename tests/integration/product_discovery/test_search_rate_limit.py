from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest

from amber.core.fetch.fetch_snapshot import SnapshotRepo
from amber.core.fetch.gateway import FetchGateway
from amber.core.fetch.receipts import ReceiptLedger
from amber.core.fetch.search_brave import BRAVE_HOST
from amber.core.fetch.terms import SourcePolicy
from amber.specialists.product_discovery.specialist import ProductDiscoverySpecialist
from tests.fakes.fake_fetch_gateway import FakeResponse, register_web
from tests.integration.toy.toy import make_context


@pytest.mark.asyncio
async def test_search_rate_limit_returns_partial_after_gateway_backoff() -> None:
    harness = make_context(
        {
            "item_id": "ITEM-SYN",
            "equipment_class": "ats",
            "requirement_set_id": "RS-SYN",
            "reason": "LATE",
        }
    )
    transport = Mock(get=AsyncMock(return_value=FakeResponse(429)))
    sleep = AsyncMock()
    gateway = FetchGateway(
        mode="ONLINE",
        policies={
            BRAVE_HOST: SourcePolicy(
                host=BRAVE_HOST, automation_allowed=True, terms_checked_at=harness.clock.today()
            ),
            "example.com": SourcePolicy(
                host="example.com",
                automation_allowed=True,
                terms_checked_at=harness.clock.today(),
                equipment_classes=("ats",),
            ),
        },
        snapshots=SnapshotRepo(),
        ledger=ReceiptLedger(),
        register_web=register_web,
        clock=harness.clock.now,
        http=transport,
        brave_api_key="synthetic-test-token",
        sleep=sleep,
    )
    llm = Mock()
    ctx = replace(
        harness.ctx,
        fetch=gateway,
        llm=llm,
        profile=harness.ctx.profile.model_copy(update={"web_mode": "ONLINE"}),
        specialist_id="product_discovery",
        tool="product_discovery.find_alternatives",
        request=harness.ctx.request.model_copy(update={"mode": "ONLINE", "document_ids": []}),
    )
    result = await ProductDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
    assert result.status == "partial", result.errors
    assert [error.code for error in result.errors] == ["SOURCE_UNAVAILABLE"]
    assert transport.get.await_count == 3
    assert [call.args for call in sleep.await_args_list] == [(1,), (2,)]
    assert not result.findings
    assert not result.evidence
    llm.chat.assert_not_called()
