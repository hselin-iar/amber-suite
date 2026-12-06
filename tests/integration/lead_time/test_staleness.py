"""Lead-time staleness edges and early cutoff (DOC3 §P.5, DOC4 C9)."""

from __future__ import annotations

from pathlib import Path

import pytest

from amber.core.contract import Confidence, Evidence, EvidenceSide, EvidenceTier, Finding, Locator
from amber.core.contract.events import StaleCause
from amber.core.contract.ids import finding_id, subject_key
from amber.core.store import (
    FindingRepo,
    ParentRef,
    Ref,
    ResultRepo,
    ScopeGuard,
    Staleness,
    open_store,
    output_hash,
    sqlite_url,
)
from amber.specialists.lead_time.specialist import record_lead_time_edges
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context
from tests.unit.store.conftest import event_ctx, make_envelope

GUARD = ScopeGuard(frozenset({SCOPE_A}), price_view=False)


@pytest.mark.asyncio
async def test_quote_revision_invalidates_estimate_and_lt_ho_1_downstream_until_early_cutoff(
    tmp_path: Path,
) -> None:
    store = await open_store(sqlite_url(tmp_path / "lt_stale.db"))
    try:
        ev = Evidence(
            evidence_id="EV-Q1",
            tier=EvidenceTier.DOCUMENT_TEXT,
            side=EvidenceSide.CLAIM,
            document_id=DOC_A,
            document_version_hash="vh-q1",
            locator=Locator(page=1, bbox=None, char_span=(0, 20)),
            content_hash="ch-q1",
            quote="Lead time 14 weeks",
            verified=True,
        )
        est_fid = finding_id("lead_time.lead_time_estimate", {"item_id": "ITM-1"}, [ev.evidence_id])
        est = Finding(
            finding_id=est_fid,
            subject_key=subject_key("item", {"item_id": "ITM-1"}),
            type="lead_time.lead_time_estimate",
            statement="P50 98 days, P80 112 days.",
            severity="info",
            evidence_ids=[ev.evidence_id],
            payload={"item_id": "ITM-1", "p50_days": 98, "p80_days": 112},
            confidence=Confidence(
                band="medium", kind="judgment", calibration="uncalibrated", method="lt.pool"
            ),
        )
        sr_fid = finding_id("delivery_risk_class", {"item_id": "ITM-1"}, [ev.evidence_id])
        sr_child = Finding(
            finding_id=sr_fid,
            subject_key=subject_key("item", {"item_id": "ITM-1"}),
            type="delivery_risk_class",
            statement="Schedule class watch via LT-HO-1.",
            severity="review",
            evidence_ids=[ev.evidence_id],
            payload={"item_id": "ITM-1", "risk_class": "watch"},
            confidence=Confidence(
                band="medium", kind="extraction", calibration="uncalibrated", method="sr.code"
            ),
        )
        harness = make_context(
            {
                "items": [
                    {"item_id": "ITM-1", "equipment_class": "generator_diesel", "quantity": 1}
                ],
                "ship_to_region": {"country": "US", "postal_code": "20101"},
                "accept_default_milestones": True,
            },
            texts={DOC_A: (SCOPE_A, "Lead time 14 weeks")},
        )
        env_lt = make_envelope([est], [ev])
        env_sr = make_envelope([sr_child], [ev]).model_copy(
            update={"request_id": "REQ-SR-CHILD", "result_id": "R-SR-CHILD"}
        )
        repo = ResultRepo(store)
        await repo.save(GUARD, SCOPE_A, env_lt)
        await repo.save(GUARD, SCOPE_A, env_sr)

        st = Staleness(store)
        await record_lead_time_edges(st, harness.ctx, [est], {ev.evidence_id: ev})
        await st.record_edges(
            Ref(sr_fid, "finding"), [ParentRef(est_fid, "finding", output_hash(est))]
        )

        # New quote revision invalidates the estimate AND downstream LT-HO-1 schedule finding.
        stale = await st.invalidate(
            Ref(DOC_A, "document"),
            StaleCause(kind="document", ref=DOC_A, version_hash="vh-q2"),
            event_ctx(scope_id=SCOPE_A),
        )
        assert {r.id for r in stale} == {est_fid, sr_fid}
        findings = FindingRepo(store)
        assert findings.get(GUARD, est_fid).freshness == "stale"
        assert findings.get(GUARD, sr_fid).freshness == "stale"

        # Identical recompute stops propagation and revives LT-HO-1 child without recompute.
        await st.record_edges(Ref(est_fid, "finding"), [ParentRef(DOC_A, "document", "vh-q2")])
        outcome = await st.recomputed(est_fid, output_hash(est), event_ctx(scope_id=SCOPE_A))
        assert outcome.early_cutoff is True
        assert outcome.revived == [sr_fid]
        assert findings.get(GUARD, est_fid).freshness == "fresh"
        assert findings.get(GUARD, sr_fid).freshness == "fresh"
    finally:
        await store.stop()
