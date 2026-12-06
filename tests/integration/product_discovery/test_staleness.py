"""Product discovery staleness edge recording and early cutoff (DOC3 §P.5, DOC4 C9)."""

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
from amber.specialists.product_discovery.specialist import record_product_discovery_edges
from tests.integration.toy.toy import DOC_A, DOC_B, SCOPE_A, make_context
from tests.unit.store.conftest import event_ctx, make_envelope

GUARD = ScopeGuard(frozenset({SCOPE_A}), price_view=False)


@pytest.mark.asyncio
async def test_datasheet_and_clause_revision_staleness_and_early_cutoff(tmp_path: Path) -> None:
    store = await open_store(sqlite_url(tmp_path / "pd_stale.db"))
    try:
        ev_ds = Evidence(
            evidence_id="EV-DS1",
            tier=EvidenceTier.DOCUMENT_TEXT,
            side=EvidenceSide.CLAIM,
            document_id=DOC_A,
            document_version_hash="vh-ds-1",
            locator=Locator(page=1, bbox=None, char_span=(0, 20)),
            content_hash="ch-ds-1",
            quote="Rated 2000 kW standby",
            verified=True,
        )
        ev_other = Evidence(
            evidence_id="EV-DS2",
            tier=EvidenceTier.DOCUMENT_TEXT,
            side=EvidenceSide.CLAIM,
            document_id=DOC_B,
            document_version_hash="vh-ds-2",
            locator=Locator(page=1, bbox=None, char_span=(0, 20)),
            content_hash="ch-ds-2",
            quote="Rated 1500 kW",
            verified=True,
        )
        cell_a_fid = finding_id(
            "product_discovery.matrix_cell", {"p": "PRD-1"}, [ev_ds.evidence_id]
        )
        cell_a = Finding(
            finding_id=cell_a_fid,
            subject_key=subject_key("matrix_cell", {"product_id": "PRD-1", "requirement_id": "R1"}),
            type="product_discovery.matrix_cell",
            statement="PRD-1 meets R1.",
            severity="info",
            evidence_ids=[ev_ds.evidence_id],
            payload={"product_id": "PRD-1", "requirement_id": "R1", "status": "MET_BY_EVIDENCE"},
            confidence=Confidence(
                band="high", kind="extraction", calibration="uncalibrated", method="pd.cells"
            ),
        )
        comp_a_fid = finding_id(
            "product_discovery.candidate_completeness", {"p": "PRD-1"}, [ev_ds.evidence_id]
        )
        comp_a = Finding(
            finding_id=comp_a_fid,
            subject_key=subject_key("candidate_completeness", {"product_id": "PRD-1"}),
            type="product_discovery.candidate_completeness",
            statement="1 of 1 met.",
            severity="info",
            evidence_ids=[ev_ds.evidence_id],
            payload={"product_id": "PRD-1", "completeness_pct": "100", "unknown_count": 0},
            confidence=Confidence(
                band="high", kind="extraction", calibration="uncalibrated", method="pd.completeness"
            ),
        )
        cell_b_fid = finding_id(
            "product_discovery.matrix_cell", {"p": "PRD-2"}, [ev_other.evidence_id]
        )
        cell_b = Finding(
            finding_id=cell_b_fid,
            subject_key=subject_key("matrix_cell", {"product_id": "PRD-2", "requirement_id": "R1"}),
            type="product_discovery.matrix_cell",
            statement="PRD-2 meets R1.",
            severity="info",
            evidence_ids=[ev_other.evidence_id],
            payload={"product_id": "PRD-2", "requirement_id": "R1", "status": "MET_BY_EVIDENCE"},
            confidence=Confidence(
                band="high", kind="extraction", calibration="uncalibrated", method="pd.cells"
            ),
        )
        harness = make_context(
            {
                "item_id": "ITM-1",
                "equipment_class": "generator_diesel",
                "spec_ref": {"document_id": DOC_A, "section": "26 32 13"},
                "reason": "LATE",
            },
            texts={DOC_A: (SCOPE_A, "Rated 2000 kW"), DOC_B: (SCOPE_A, "Rated 1500 kW")},
        )
        env = make_envelope([cell_a, comp_a, cell_b], [ev_ds, ev_other])
        await ResultRepo(store).save(GUARD, SCOPE_A, env)

        st = Staleness(store)
        await record_product_discovery_edges(
            st,
            harness.ctx,
            [cell_a, comp_a, cell_b],
            {ev_ds.evidence_id: ev_ds, ev_other.evidence_id: ev_other},
        )
        # Ensure comp_a only depends on cell_a so early cutoff revives it cleanly.
        await st.record_edges(
            Ref(comp_a_fid, "finding"), [ParentRef(cell_a_fid, "finding", output_hash(cell_a))]
        )

        stale = await st.invalidate(
            Ref(DOC_A, "document"),
            StaleCause(kind="document", ref=DOC_A, version_hash="vh-ds-1-rev2"),
            event_ctx(scope_id=SCOPE_A),
        )
        assert {r.id for r in stale} == {cell_a_fid, comp_a_fid}
        findings = FindingRepo(store)
        assert findings.get(GUARD, cell_a_fid).freshness == "stale"
        assert findings.get(GUARD, comp_a_fid).freshness == "stale"
        assert findings.get(GUARD, cell_b_fid).freshness == "fresh"

        # Identical recompute of cell_a stops propagation and revives comp_a cleanly.
        await st.record_edges(
            Ref(cell_a_fid, "finding"), [ParentRef(DOC_A, "document", "vh-ds-1-rev2")]
        )
        outcome = await st.recomputed(cell_a_fid, output_hash(cell_a), event_ctx(scope_id=SCOPE_A))
        assert outcome.early_cutoff is True
        assert outcome.revived == [comp_a_fid]
        assert findings.get(GUARD, cell_a_fid).freshness == "fresh"
        assert findings.get(GUARD, comp_a_fid).freshness == "fresh"
    finally:
        await store.stop()
