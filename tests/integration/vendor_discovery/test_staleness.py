"""Vendor discovery staleness edges, early cutoff, snapshot replace, and redirects (DOC4 C9)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from amber.core.contract import Confidence, Evidence, EvidenceSide, EvidenceTier, Finding
from amber.core.contract.events import StaleCause
from amber.core.contract.ids import finding_id, subject_key
from amber.core.store import (
    ParentRef,
    Ref,
    ResultRepo,
    ScopeGuard,
    Staleness,
    open_store,
    output_hash,
    sqlite_url,
)
from amber.specialists.vendor_discovery.handoffs import record_vd_edges
from tests.integration.toy.toy import SCOPE_A, make_context
from tests.unit.store.conftest import event_ctx, make_envelope

GUARD = ScopeGuard(frozenset({SCOPE_A}), price_view=False)


def _cand_ev(eid: str, doc_id: str, doc_hash: str) -> Evidence:
    return Evidence(
        evidence_id=eid,
        tier=EvidenceTier.DOCUMENT_TEXT,
        side=EvidenceSide.CLAIM,
        document_id=doc_id,
        document_version_hash=doc_hash,
        locator=None,
        content_hash="ch-" + eid,
        quote="SAM active registration",
        verified=True,
    )


def _cand_finding(company_id: str, ev: Evidence) -> Finding:
    subj = {"company_id": company_id}
    return Finding(
        finding_id=finding_id("vendor_discovery.vendor_candidate", subj, [ev.evidence_id]),
        subject_key=subject_key("company", subj),
        type="vendor_discovery.vendor_candidate",
        statement=f"Verified candidate {company_id}.",
        severity="info",
        evidence_ids=[ev.evidence_id],
        payload={"company_id": company_id, "legal_name": f"{company_id} LLC"},
        confidence=Confidence(
            band="high", kind="extraction", calibration="uncalibrated", method="vd.reg"
        ),
    )


def _pq_child(company_id: str, cand: Finding) -> Finding:
    subj = {"criteria_set_id": "CS-1", "company_id": company_id, "criterion_id": "C-1"}
    return Finding(
        finding_id=finding_id("criterion_result", subj, [cand.finding_id]),
        subject_key=subject_key("criterion", subj),
        type="criterion_result",
        statement=f"Prequal criterion using {company_id}.",
        severity="info",
        evidence_ids=list(cand.evidence_ids),
        payload={"criteria_set_id": "CS-1", "company_id": company_id, "criterion_id": "C-1"},
        confidence=Confidence(
            band="high", kind="extraction", calibration="uncalibrated", method="pq.code"
        ),
    )


@pytest.mark.asyncio
async def test_registry_change_invalidates_candidate_and_prequal_with_early_cutoff(
    tmp_path: Path,
) -> None:
    store = await open_store(sqlite_url(tmp_path / "vd_stale.db"))
    try:
        ev1 = _cand_ev("EV-V1", "REG-SAM-1", "vh-sam-1")
        ev2 = _cand_ev("EV-V2", "REG-SAM-2", "vh-sam-2")
        c1 = _cand_finding("CMP-1", ev1)
        c2 = _cand_finding("CMP-2", ev2)
        pq1 = _pq_child("CMP-1", c1)

        harness = make_context(
            {"need": {"kind": "TRADE", "trade_code": "ELECTRICAL", "scope_summary": "Sub"}},
        )
        ctx = replace(
            harness.ctx,
            request=harness.ctx.request.model_copy(update={"snapshot_id": "SNAP-1"}),
        )
        env = make_envelope([c1, c2, pq1], [ev1, ev2])
        await ResultRepo(store).save(GUARD, SCOPE_A, env)

        st = Staleness(store)
        await record_vd_edges(
            st,
            ctx,
            [c1, c2],
            {ev1.evidence_id: ev1, ev2.evidence_id: ev2},
            registry_parents={"CMP-1": [ParentRef("sam:SAM-1", "registry_row", "rh-1")]},
        )
        await st.record_edges(
            Ref(pq1.finding_id, "finding"),
            [ParentRef(c1.finding_id, "finding", output_hash(c1))],
        )

        # Changed registry row only hits c1 + its prequal edge, not c2.
        stale = await st.invalidate(
            Ref("sam:SAM-1", "registry_row"),
            StaleCause(kind="registry_row", ref="sam:SAM-1", version_hash="rh-2"),
            event_ctx(scope_id=SCOPE_A),
        )
        assert {r.id for r in stale} == {c1.finding_id, pq1.finding_id}

        # Identical recompute stops propagation and revives pq1.
        await st.record_edges(
            Ref(c1.finding_id, "finding"),
            [
                ParentRef("SNAP-1", "snapshot", "SNAP-1"),
                ParentRef("sam:SAM-1", "registry_row", "rh-2"),
            ],
        )
        outcome = await st.recomputed(c1.finding_id, output_hash(c1), event_ctx(scope_id=SCOPE_A))
        assert outcome.early_cutoff is True
        assert outcome.revived == [pq1.finding_id]

        # Snapshot replacement invalidates all snapshot-parented candidates.
        snap_stale = await st.invalidate(
            Ref("SNAP-1", "snapshot"),
            StaleCause(kind="snapshot", ref="SNAP-1", version_hash="SNAP-2"),
            event_ctx(scope_id=SCOPE_A),
        )
        assert {r.id for r in snap_stale} >= {c1.finding_id, c2.finding_id}
    finally:
        await store.stop()
