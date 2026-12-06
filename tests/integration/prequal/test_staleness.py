"""Pre-qualification staleness edges, COI early cutoff, and redirect re-key (DOC4 C9)."""

from __future__ import annotations

from pathlib import Path

import pytest

from amber.core.contract import Confidence, Evidence, EvidenceSide, EvidenceTier, Finding, Locator
from amber.core.contract.events import StaleCause
from amber.core.contract.ids import finding_id, subject_key
from amber.core.coordinator.freshness import Freshness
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
from amber.specialists.prequal.specialist import record_prequal_edges, rekey_vendor_company_id
from tests.integration.toy.toy import DOC_A, DOC_B, SCOPE_A, make_context
from tests.unit.store.conftest import event_ctx, make_envelope

GUARD = ScopeGuard(frozenset({SCOPE_A}), price_view=False)


def _pq_ev(eid: str, doc_id: str, doc_hash: str) -> Evidence:
    return Evidence(
        evidence_id=eid,
        tier=EvidenceTier.DOCUMENT_TEXT,
        side=EvidenceSide.CLAIM,
        document_id=doc_id,
        document_version_hash=doc_hash,
        locator=Locator(page=1, bbox=None, char_span=(0, 18)),
        content_hash="ch-" + eid,
        quote="GL $2,000,000 each occurrence",
        verified=True,
    )


def _crit(company_id: str, cid: str, ev: Evidence) -> Finding:
    subj = {"criteria_set_id": "CS-1", "company_id": company_id, "criterion_id": cid}
    return Finding(
        finding_id=finding_id("criterion_result", subj, [ev.evidence_id]),
        subject_key=subject_key("criterion", subj),
        type="criterion_result",
        statement=f"{company_id} {cid} criterion met.",
        severity="info",
        evidence_ids=[ev.evidence_id],
        payload={"criteria_set_id": "CS-1", "company_id": company_id, "criterion_id": cid},
        confidence=Confidence(
            band="high", kind="extraction", calibration="uncalibrated", method="pq.code"
        ),
    )


def _summary(company_id: str, ev: Evidence) -> Finding:
    subj = {"criteria_set_id": "CS-1", "company_id": company_id}
    return Finding(
        finding_id=finding_id("vendor_screen_summary", subj, [ev.evidence_id]),
        subject_key=subject_key("vendor_screen", subj),
        type="vendor_screen_summary",
        statement=f"{company_id} screen summary.",
        severity="info",
        evidence_ids=[ev.evidence_id],
        payload={
            "criteria_set_id": "CS-1",
            "company_id": company_id,
            "screen_result": "criteria_met",
        },
        confidence=Confidence(
            band="high", kind="extraction", calibration="uncalibrated", method="pq.agg"
        ),
    )


@pytest.mark.asyncio
async def test_coi_revision_invalidates_only_that_vendor_and_early_cutoff_revives_summary(
    tmp_path: Path,
) -> None:
    store = await open_store(sqlite_url(tmp_path / "pq_stale.db"))
    try:
        ev1 = _pq_ev("EV-C1", DOC_A, "vh-coi-1")
        ev2 = _pq_ev("EV-C2", DOC_B, "vh-coi-2")
        c1 = _crit("CMP-1", "C-GL", ev1)
        s1 = _summary("CMP-1", ev1)
        c2 = _crit("CMP-2", "C-GL", ev2)
        s2 = _summary("CMP-2", ev2)

        harness = make_context(
            {"criteria_set_id": "CS-1", "criteria_set_hash": "a" * 64, "vendors": []},
            texts={DOC_A: (SCOPE_A, "COI 1"), DOC_B: (SCOPE_A, "COI 2")},
        )
        env = make_envelope([c1, s1, c2, s2], [ev1, ev2])
        await ResultRepo(store).save(GUARD, SCOPE_A, env)

        st = Staleness(store)
        await record_prequal_edges(
            st,
            harness.ctx,
            [c1, s1, c2, s2],
            {ev1.evidence_id: ev1, ev2.evidence_id: ev2},
            criteria_set_id="CS-1",
            criteria_set_hash="a" * 64,
        )

        # Renewed COI for CMP-1 only invalidates c1 + s1; CMP-2 stays fresh.
        stale = await st.invalidate(
            Ref(DOC_A, "document"),
            StaleCause(kind="document", ref=DOC_A, version_hash="vh-coi-1-renewed"),
            event_ctx(scope_id=SCOPE_A),
        )
        assert {r.id for r in stale} == {c1.finding_id, s1.finding_id}
        fresh_view = Freshness(store).check_freshness(GUARD, env.result_id)
        assert not fresh_view.fresh
        assert set(fresh_view.stale_finding_ids) == {c1.finding_id, s1.finding_id}
        findings = FindingRepo(store)
        assert findings.get(GUARD, c2.finding_id).freshness == "fresh"
        assert findings.get(GUARD, s2.finding_id).freshness == "fresh"

        # Identical recompute stops propagation and revives s1 cleanly.
        await st.record_edges(
            Ref(c1.finding_id, "finding"),
            [ParentRef(DOC_A, "document", "vh-coi-1-renewed")],
        )
        outcome = await st.recomputed(c1.finding_id, output_hash(c1), event_ctx(scope_id=SCOPE_A))
        assert outcome.early_cutoff is True
        assert outcome.revived == [s1.finding_id]
        assert Freshness(store).check_freshness(GUARD, env.result_id).fresh

        # Redirect re-key helper remaps survivor company_id deterministically.
        assert rekey_vendor_company_id("CMP-OLD", {"CMP-OLD": "CMP-SURVIVOR"}) == "CMP-SURVIVOR"
    finally:
        await store.stop()
