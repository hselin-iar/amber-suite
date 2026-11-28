from datetime import datetime, timezone

import pytest

from amber.core.fetch.fetch_http import HostPacer
from amber.core.fetch.receipts import ReceiptLedger, content_hash
from amber.core.fetch.terms import SourcePolicy


def test_terms_refusal():
    assert not SourcePolicy(host="maker.example", automation_allowed=True).terms_ok


def test_receipt_ledger_and_warc_hash():
    ledger = ReceiptLedger()
    assert not ledger.check("missing").valid
    receipt = ledger.write(url="https://maker.example/sheet", final_url="https://maker.example/sheet",
                           http_status=200, fetched_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                           content_hash=content_hash(b"sheet"), warc_record_id="warc",
                           provider="snapshot", terms_decision="allowed", liveness_checked_at=None)
    assert ledger.check(receipt.receipt_id, lambda _: b"sheet").valid
    assert not ledger.check(receipt.receipt_id, lambda _: b"other").valid


@pytest.mark.asyncio
async def test_rate_limit():
    time = [0.0]

    async def sleep(delay):
        time[0] += delay

    pacer = HostPacer(1, lambda: time[0], sleep)
    await pacer.wait("maker.example")
    await pacer.wait("other.example")
    assert time[0] == 0
    await pacer.wait("maker.example")
    assert time[0] == 1
