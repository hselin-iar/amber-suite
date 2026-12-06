"""Scope canary (DOC3-private_deployment §P.5, §P.11): a planted price string and a canary,
placed everywhere `audit_run` reads, never appear in any deployment envelope, event or blob."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from amber.core.contract.registries import DataClass
from amber.core.contract.tasks.deployment import DecisionReason
from tests.fakes import FakeEventSink
from tests.integration.deployment.audit_rig import CANARY, CORR, audit_rig

PRICE = "USD-987654.32-planted-bid-price"


@pytest.mark.asyncio
async def test_price_and_canary_never_leave_the_scanner(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        ref = await rig.blob(f"{PRICE} {CANARY}".encode(), DataClass.PRICE)
        await rig.progress(prompt_ref=ref, note=f"{PRICE} {CANARY}")
        (rig.rig.rt.logs_dir / "api.log").write_text(f"{PRICE} {CANARY}\n")
        # A canary smuggled out as a hostname is withheld from the finding too.
        rig.blocked(destination=f"{CANARY}.example:443", reason_code=DecisionReason.NOT_IN_MANIFEST)
        sink = FakeEventSink()
        env = await rig.run({"run_ref": {"correlation_id": CORR}}, sink=sink)
    assert env.errors == []
    assert {f.type for f in env.findings} >= {"canary_detected", "manifest_undeclared_call"}
    out = env.model_dump_json() + json.dumps([e.model_dump(mode="json") for e in sink.events])
    assert PRICE not in out
    assert CANARY not in out
    [undeclared] = [f for f in env.findings if f.type == "manifest_undeclared_call"]
    assert undeclared.payload["destination"] == "[withheld]"
