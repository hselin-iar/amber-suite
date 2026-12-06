"""Private-mode integration tests for compliance (DOC4 B10, DOC3 §P.11).

Verifies:
- LOCAL_ONLY private profile prohibits ONLINE mode;
- private pipeline and fake-local-endpoint runs emit verified findings with zero sockets;
- J6/J7 capability_downgrade caps confidence band at <= medium;
- dead local alias raises MODEL_UNAVAILABLE without cloud fallback.
"""

from __future__ import annotations

import dataclasses
import socket
from decimal import Decimal
from pathlib import Path

import pytest

from amber.core.agent.loop import AgentLoop, register_agentic_runner
from amber.core.contract import Access
from amber.core.contract.registries import ErrorCode
from amber.core.store import ScopeGuard, open_store, sqlite_url
from amber.core.wiring import StoreHandle
from amber.specialists.compliance.rules.release import apply_sc14
from amber.specialists.compliance.specialist import ComplianceSpecialist
from tests.conftest import NetworkBlockedError
from tests.integration.compliance.replays import (
    SCENARIOS,
    ReplayScenario,
    build_pdf_fixture_docs,
    make_integration_context,
)
from tests.unit.llm.fake_openai import FakeOpenAIServer
from tests.unit.llm.helpers import make_gateway, standard_models


def _assert_network_blocked() -> None:
    s = socket.socket()
    try:
        with pytest.raises(NetworkBlockedError):
            s.connect(("1.2.3.4", 443))
    finally:
        s.close()


def test_capability_downgrade_caps_judgment_band_to_medium() -> None:
    calibration = {
        "high": Decimal("0.98"),
        "medium": Decimal("0.90"),
        "low": Decimal("0.70"),
    }
    cloud_band, cloud_reason = apply_sc14(
        verified_all=True,
        agreement=Decimal("1.0"),
        tier="manufacturer_datasheet",
        qualifier="firm",
        judgment=True,
        capability_downgrade=False,
        calibration=calibration,
        verdict_class="compliant",
        compliant_lb=Decimal("0.95"),
        adverse_lb=Decimal("0.90"),
        agreement_min=Decimal("0.66"),
    )
    assert cloud_band == "high"
    assert cloud_reason == "measured"

    priv_band, priv_reason = apply_sc14(
        verified_all=True,
        agreement=Decimal("1.0"),
        tier="manufacturer_datasheet",
        qualifier="firm",
        judgment=True,
        capability_downgrade=True,
        calibration=calibration,
        verdict_class="compliant",
        compliant_lb=Decimal("0.95"),
        adverse_lb=Decimal("0.85"),
        agreement_min=Decimal("0.66"),
    )
    assert priv_band in ("medium", "low")
    assert priv_band != "high"
    assert priv_reason in ("measured", "calibration threshold not met")


@pytest.mark.asyncio
async def test_compliance_private_profile_network_off_and_model_unavailable(
    tmp_path: Path,
) -> None:
    _assert_network_blocked()
    priv_scenario = ReplayScenario(
        name="submittal_private",
        tool="compliance.check_submittal",
        profile="private",
        size="medium",
    )
    store = await open_store(sqlite_url(tmp_path / "comp_priv.db"))
    try:
        docs, verifier, doc_ids = build_pdf_fixture_docs(tmp_path)
        guard = ScopeGuard.for_run(
            ["SCOPE-1"], Access(roles=["submittal_reviewer"], price_view=False)
        )
        sh = StoreHandle(store, guard, "SCOPE-1")

        priv_gw, _ = make_gateway(standard_models(), "private", FakeOpenAIServer())
        # 1) Private LOCAL_ONLY blocks ONLINE mode
        ctx_online, _ = make_integration_context(
            tmp_path / "online",
            scenario=priv_scenario,
            mode="pipeline",
            llm=priv_gw,
            store=sh,
            docs=docs,
            verifier=verifier,
            doc_ids=doc_ids,
        )
        req_online = ctx_online.request.model_copy(update={"mode": "ONLINE"})
        env_online = await ComplianceSpecialist().run(
            priv_scenario.tool,
            req_online,
            ctx_online,
        )
        assert env_online.status == "blocked"
        assert env_online.findings == []

        # 2) Private pipeline OFFLINE_SNAPSHOT runs offline cleanly with zero sockets & apply_sc14
        ctx_pipe, _ = make_integration_context(
            tmp_path / "pipe",
            scenario=priv_scenario,
            mode="pipeline",
            llm=priv_gw,
            store=sh,
            docs=docs,
            verifier=verifier,
            doc_ids=doc_ids,
        )
        env_pipe = await ComplianceSpecialist().run(
            priv_scenario.tool,
            ctx_pipe.request,
            ctx_pipe,
        )
        assert env_pipe.status == "complete", env_pipe.errors
        assert env_pipe.findings
        assert env_pipe.evidence
        assert all(ev.verified for ev in env_pipe.evidence)
        assert any(
            f.type.startswith("verdict_") and "apply_sc14" in f.confidence.method
            for f in env_pipe.findings
        )

        # 3) Dead local LLM endpoint -> MODEL_UNAVAILABLE with zero cloud fallback
        register_agentic_runner(AgentLoop)
        server = FakeOpenAIServer()
        server.down_hosts.add("llm:8080")
        gateway, _ = make_gateway(standard_models(), "private", server)
        ctx_down, _ = make_integration_context(
            tmp_path / "down",
            scenario=dataclasses.replace(
                SCENARIOS["build_medium"],
                name="build_priv_down",
                profile="private",
            ),
            mode="agentic",
            llm=gateway,
            store=sh,
            docs=docs,
            verifier=verifier,
            doc_ids=doc_ids,
        )
        env_down = await ComplianceSpecialist().run(
            "compliance.build_requirement_set",
            ctx_down.request,
            ctx_down,
        )
        assert any(e.code == ErrorCode.MODEL_UNAVAILABLE for e in env_down.errors)
        assert server.hosts == ["llm:8080"]
    finally:
        await store.stop()
        store.close()
