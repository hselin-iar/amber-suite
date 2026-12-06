"""Integration tests for bid_leveling B7 seams, link-back, redirects, and staleness."""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from amber.core.contract import (
    Access,
    Confidence,
)
from amber.core.contract.events import StaleCause
from amber.core.contract.finding import Finding
from amber.core.contract.tasks.compliance import CheckCandidateTask
from amber.core.contract.tasks.lead_time import CheckQuoteTask
from amber.core.contract.tasks.prequal import AssessVendorsTask
from amber.core.contract.tasks.schedule_risk import RunDeliveryScenariosTask
from amber.core.contract.tasks.vendor_discovery import ResolveEntityTask
from amber.core.store import (
    EventContext,
    FindingRepo,
    Ref,
    ResultRepo,
    ScopeGuard,
    Staleness,
    open_store,
    output_hash,
)
from amber.core.wiring import StoreHandle
from amber.specialists.bid_leveling import BidLevelingSpecialist
from amber.specialists.bid_leveling import handoffs as bl_handoffs
from tests.integration.bid_leveling.replays import (
    _MemoryDocs,  # pyright: ignore[reportPrivateUsage]
    make_harness,
    syn_p1_docs,
    syn_p1_task,
)


class _TestClock:
    def now(self) -> datetime:
        return datetime(2026, 11, 20, 12, 0, tzinfo=UTC)

    def today(self) -> date:
        return date(2026, 11, 20)


class _UpstreamFindings:
    def __init__(self, by_result: dict[str, list[Finding]]) -> None:
        self._by_result = by_result

    def for_result(self, result_id: str) -> list[Finding]:
        return list(self._by_result.get(result_id, []))

    def get(self, fid: str) -> Finding:
        for flist in self._by_result.values():
            for f in flist:
                if f.finding_id == fid:
                    return f
        raise KeyError(fid)


def _dummy_finding(
    fid: str,
    ftype: str,
    payload: dict[str, Any],
    *,
    evidence_ids: list[str] | None = None,
) -> Finding:
    return Finding(
        finding_id=fid,
        subject_key=f"SK-{fid}",
        type=ftype,
        statement=f"{ftype} statement",
        severity="review",
        values=[],
        confidence=Confidence(
            band="medium",
            value=Decimal("0.85"),
            kind="extraction",
            calibration="uncalibrated",
            method="code",
        ),
        evidence_ids=evidence_ids or ["EV-1"],
        payload=payload,
    )


def _extended_syn_p1_docs() -> _MemoryDocs:
    base = syn_p1_docs()
    base_texts: dict[str, str] = getattr(base, "_texts", {})
    tuples = [
        (did, rec.scope_id, rec.doc_type, text)
        for did, text in base_texts.items()
        for rec in [base.document(did)]
    ]
    tuples.extend(
        [
            (
                "DOC-CRED-A",
                "SCOPE-BID-A",
                "vendor_credential",
                "Active contractor licence VA-112233",
            ),
            (
                "DOC-DS-A",
                "SCOPE-BID-A",
                "datasheet",
                "Alternate 2000kW generator technical datasheet",
            ),
        ]
    )
    return _MemoryDocs(tuples)


def test_pipeline_run_emits_validated_handoffs_across_all_bl_seams() -> None:
    task, doc_ids, scopes = syn_p1_task()
    task["prequal_criteria_set_id"] = "CS-SEAM"
    task["scenario_labels"] = [
        {"bidder_id": "BID-A", "scenario_label": "SCEN_A"},
        {"bidder_id": "BID-B", "scenario_label": "SCEN_B"},
    ]
    task["need_by_date"] = {"date": "2027-06-01", "evidence_id": "EV-NB"}
    task["bids"][0]["company_id"] = "CMP-ALPHA"
    task["bids"][1]["company_id"] = None
    task["bids"][0]["document_ids"] = [*task["bids"][0]["document_ids"], "DOC-CRED-A", "DOC-DS-A"]
    docs = _extended_syn_p1_docs()
    doc_ids = [*doc_ids, "DOC-CRED-A", "DOC-DS-A"]

    h = make_harness(
        tool="bid_leveling.level_bids",
        task=task,
        doc_ids=doc_ids,
        docs=docs,
        scope_ids=scopes,
        mode="pipeline",
        llm=None,
        max_parallel_units=3,
    )
    spec = BidLevelingSpecialist()
    env = asyncio.run(spec.run("bid_leveling.level_bids", h.ctx.request, h.ctx))
    assert env.errors == []

    reasons = [hr.reason_code for hr in env.handoff_requests]
    assert "BL-HO-2" in reasons
    assert "BL-HO-3" in reasons
    assert "BL-HO-4" in reasons
    assert "BL-HO-5" in reasons
    assert "REVIEW_REQUESTED" in reasons

    for hr in env.handoff_requests:
        bl_handoffs.assert_price_free(hr.task)
        assert hr.mode == "same_run"
        if hr.reason_code == "BL-HO-1":
            CheckCandidateTask.model_validate(hr.task)
        elif hr.reason_code == "BL-HO-2":
            CheckQuoteTask.model_validate(hr.task)
        elif hr.reason_code == "BL-HO-3":
            RunDeliveryScenariosTask.model_validate(hr.task)
        elif hr.reason_code == "BL-HO-4":
            AssessVendorsTask.model_validate({**hr.task, "criteria_set_hash": "sha256:" + "0" * 64})
        elif hr.reason_code == "BL-HO-5":
            ResolveEntityTask.model_validate(hr.task)


def test_recompute_consumes_upstream_entity_resolved_and_rejects_spoof() -> None:
    task, doc_ids, scopes = syn_p1_task()
    task["bids"][1]["company_id"] = None
    task["upstream_results"] = [
        {
            "reason_code": "BL-HO-5",
            "result_id": "RES-VD-OK",
            "bidder_id": "BID-B",
            "caller_finding_ids": ["F-BL-UNRES-B"],
        },
        {
            "reason_code": "BL-HO-1",
            "result_id": "RES-SPOOF",
            "bidder_id": "BID-B",
            "caller_finding_ids": ["F-BL-UNRES-B"],
        },
    ]
    upstream = _UpstreamFindings(
        {
            "RES-VD-OK": [
                _dummy_finding(
                    "F-VD-1",
                    "entity_resolved",
                    {
                        "record_ref": "BID-B",
                        "company_id": "CMP-BETA-CONFIRMED",
                        "identity_status": "REGISTRY_MATCHED",
                        "caller_finding_ids": ["F-BL-UNRES-B"],
                    },
                )
            ],
            "RES-SPOOF": [
                _dummy_finding(
                    "F-SC-SPOOF",
                    "verdict_compliant",
                    {
                        "bidder_id": "BID-B",
                        "caller_finding_ids": ["F-SOMEONE-ELSE"],
                    },
                )
            ],
        }
    )

    h = make_harness(
        tool="bid_leveling.level_bids",
        task=task,
        doc_ids=doc_ids,
        docs=syn_p1_docs(),
        scope_ids=scopes,
        mode="pipeline",
        llm=None,
    )
    ctx = dataclasses.replace(h.ctx, findings=upstream)
    env = asyncio.run(BidLevelingSpecialist().run("bid_leveling.level_bids", ctx.request, ctx))
    assert env.errors == []
    link_checks = [c for c in env.checks_run if c.check_id == "BL-LINKBACK"]
    by_loc = {c.location: c.result for c in link_checks}
    assert by_loc["RES-VD-OK"] == "pass"
    assert by_loc["RES-SPOOF"] == "fail"
    dc_b = [
        f
        for f in env.findings
        if f.type == "delivery_claim" and f.payload.get("bidder_id") == "BID-B"
    ]
    assert dc_b
    assert dc_b[0].payload.get("company_id") == "CMP-BETA-CONFIRMED"


def test_staleness_edges_early_cutoff_and_company_redirect(tmp_path: Path) -> None:
    async def _run() -> None:
        store = await open_store(f"sqlite:///{tmp_path / 'bl_stale.db'}")
        try:
            task, doc_ids, scopes = syn_p1_task()
            guard = ScopeGuard.for_run(scopes, Access(roles=["estimator"], price_view=True))
            store_handle = StoreHandle(store=store, guard=guard, write_scope="SCOPE-PKG")

            from sqlalchemy import text

            now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC).replace(tzinfo=None)

            def _seed_company(conn: Any) -> None:
                conn.execute(
                    text(
                        "INSERT INTO company "
                        "(company_id, legal_name, legal_form, identity_status, "
                        "entity_status, created_at) "
                        "VALUES (:cid, :ln, :lf, :ids, :es, :ca)"
                    ),
                    [
                        {
                            "cid": "CMP-A-OLD",
                            "ln": "Old Co",
                            "lf": "corp",
                            "ids": "REGISTRY_MATCHED",
                            "es": "INACTIVE_PER_REGISTRY",
                            "ca": now,
                        },
                        {
                            "cid": "CMP-A-NEW",
                            "ln": "Merged Survivor Co",
                            "lf": "corp",
                            "ids": "MULTI_SOURCE_CONFIRMED",
                            "es": "ACTIVE_PER_REGISTRY",
                            "ca": now,
                        },
                    ],
                )
                conn.execute(
                    text(
                        "INSERT INTO company_redirect (old_company_id, new_company_id, kind, at) "
                        "VALUES (:old, :new, :k, :at)"
                    ),
                    {"old": "CMP-A-OLD", "new": "CMP-A-NEW", "k": "merge", "at": now},
                )

            await store.write(_seed_company)

            task["bids"][0]["company_id"] = "CMP-A-OLD"
            h = make_harness(
                tool="bid_leveling.level_bids",
                task=task,
                doc_ids=doc_ids,
                docs=syn_p1_docs(),
                scope_ids=scopes,
                mode="pipeline",
                llm=None,
            )
            ctx = dataclasses.replace(h.ctx, store=store_handle)
            spec = BidLevelingSpecialist()
            env = await spec.run("bid_leveling.level_bids", ctx.request, ctx)
            assert env.errors == []

            redir_checks = [c for c in env.checks_run if c.check_id == "BL-COMPANY-REDIRECT"]
            assert len(redir_checks) == 1
            assert redir_checks[0].result == "pass"
            assert "CMP-A-NEW" in redir_checks[0].message

            rrepo = ResultRepo(store)
            await rrepo.save(guard, "SCOPE-PKG", env)

            rng_a = next(
                f
                for f in env.findings
                if f.type == "leveled_range" and f.payload.get("bidder_id") == "BID-A"
            )
            ord_f = next(f for f in env.findings if f.type == "ordering_statement")

            st = Staleness(store)
            ev_ctx = EventContext(
                correlation_id=env.correlation_id,
                request_id=env.request_id,
                run_id=env.run.run_id,
                span_id="SP-1",
                specialist="bid_leveling",
                scope_id="SCOPE-PKG",
                clock=_TestClock(),
            )
            stale = await st.invalidate(
                Ref(id="DOC-BID-A", kind="document"),
                StaleCause(kind="document", ref="DOC-BID-A", version_hash="v2"),
                ev_ctx,
            )
            stale_ids = {r.id for r in stale}
            assert rng_a.finding_id in stale_ids
            assert ord_f.finding_id in stale_ids

            sys_guard = ScopeGuard.system_scan()
            frepo = FindingRepo(store)
            assert rng_a.finding_id in set(frepo.stale(sys_guard))
            assert ord_f.finding_id in set(frepo.stale(sys_guard))

            await st.record_edges(Ref(id=rng_a.finding_id, kind="finding"), [])
            out = await st.recomputed(rng_a.finding_id, output_hash(rng_a), ev_ctx)
            assert out.early_cutoff is True
            assert ord_f.finding_id in out.revived
            assert ord_f.finding_id not in set(frepo.stale(sys_guard))

            # Peer doc change invalidates price_screen (if emitted), and config invalidates range
            stale_peer = await st.invalidate(
                Ref(id="DOC-BID-B", kind="document"),
                StaleCause(kind="document", ref="DOC-BID-B", version_hash="v2"),
                ev_ctx,
            )
            stale_peer_ids = {r.id for r in stale_peer}
            scr_a = [
                f
                for f in env.findings
                if f.type == "price_screen" and f.payload.get("bidder_id") == "BID-A"
            ]
            for sf in scr_a:
                assert sf.finding_id in stale_peer_ids

            stale_alias = await st.invalidate(
                Ref(id="config:index_aliases.yaml", kind="config"),
                StaleCause(kind="config", ref="config:index_aliases.yaml", version_hash="v2"),
                ev_ctx,
            )
            stale_alias_ids = {r.id for r in stale_alias}
            esc_f = [f for f in env.findings if f.type == "commercial_risk"]
            for cf in esc_f:
                assert cf.finding_id in stale_alias_ids
        finally:
            await store.stop()

    asyncio.run(_run())
