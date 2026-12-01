"""Unit tests for plan_core per-bidder units, phase order, baseline, and SYN-P1 range."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from amber.core.agent import BudgetHandle, budget_for
from amber.core.contract.envelope import Access, Request
from amber.core.contract.events import TraceBlobRef
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.ids import evidence_id
from amber.core.contract.registries import DataClass, EvidenceSide, EvidenceTier
from amber.core.ingest import DocumentRecord, PageData
from amber.core.specialist import (
    BudgetCaps,
    JurisdictionView,
    ProfileView,
    RulePackView,
    RunContext,
)
from amber.core.verifier import Verifier
from amber.specialists.bid_leveling import BidLevelingSpecialist
from amber.specialists.bid_leveling.session import BidLevelingSession
from amber.specialists.bid_leveling.tools import build_toolset


class _FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 11, 20, 10, 0, tzinfo=UTC)

    def today(self) -> date:
        return date(2026, 11, 20)


@dataclass
class _Events:
    events: list[tuple[str, dict[str, Any]]]

    def __init__(self) -> None:
        self.events = []

    def emit(self, kind: str, payload: Any, /) -> None:
        self.events.append((kind, dict(payload)))


class _Blobs:
    def put(self, data: bytes, *, data_class: DataClass) -> TraceBlobRef:
        return TraceBlobRef(
            ref="TB-1",
            sha256=hashlib.sha256(data).hexdigest(),
            bytes=len(data),
            data_class=data_class,
        )

    def get(self, ref: str) -> bytes:
        return b""


class _EmptyFindings:
    def get(self, finding_id: str) -> Any:
        raise KeyError(finding_id)

    def for_result(self, result_id: str) -> list[Any]:
        return []


class _FakeDocs:
    def __init__(self, entries: list[tuple[str, str, str, str]]) -> None:
        self._items = {did: (sid, dt, txt) for did, sid, dt, txt in entries}

    def document(self, document_id: str) -> DocumentRecord:
        sid, dt, txt = self._items[document_id]
        return DocumentRecord(
            document_id=document_id,
            scope_id=sid,
            doc_type=dt,
            version="v1",
            document_version_hash=hashlib.sha256(txt.encode("utf-8")).hexdigest(),
            path=None,
            page_count=1,
        )

    def page_count(self, document_id: str) -> int:
        return 1

    def page(self, document_id: str, page_no: int) -> PageData:
        _sid, _dt, txt = self._items[document_id]
        return PageData(
            document_id=document_id,
            page_no=page_no,
            width=612.0,
            height=792.0,
            rotation=0,
            route="text",
            text=txt,
            tokens=(),
            tables=(),
        )

    def tokens(self, document_id: str, page_no: int) -> tuple[Any, ...]:
        return ()

    def tables(self, document_id: str) -> tuple[Any, ...]:
        return ()

    def resolve(self, document_id: str, locator: Locator) -> Any:
        _sid, _dt, txt = self._items[document_id]

        class _Resolved:
            text = txt
            header = None
            data_class = None

        return _Resolved()

    def cite(
        self,
        document_id: str,
        locator: Locator,
        quote: str | None = None,
        data_class: Any = None,
        *,
        side: str | None = None,
        tier: str | None = None,
        claim_supported: str | None = None,
    ) -> Evidence:
        del tier
        _sid, _dt, txt = self._items[document_id]
        q = quote or txt.splitlines()[0]
        return Evidence(
            evidence_id=evidence_id([document_id, locator.page, q]),
            tier=EvidenceTier.DOCUMENT_TEXT,
            side=EvidenceSide(side) if side else EvidenceSide.BID,
            document_id=document_id,
            document_version_hash=self.document(document_id).document_version_hash,
            locator=locator,
            content_hash=hashlib.sha256(q.encode("utf-8")).hexdigest(),
            quote=q,
            verified=True,
            data_class=data_class or DataClass.INTERNAL,
            claim_supported=claim_supported,
        )

    def open_original(self, document_id: str) -> Path:
        return Path(f"{document_id}.txt")


def _doc_repo(entries: list[tuple[str, str, str, str]]) -> _FakeDocs:
    return _FakeDocs(entries)


def _make_ctx(
    tool: str,
    task: dict[str, Any],
    docs: _FakeDocs,
    doc_ids: list[str],
    scopes: frozenset[str],
    *,
    raw_task: dict[str, Any] | None = None,
) -> tuple[RunContext, _Events]:
    access = Access(roles=["estimator"], price_view=True)
    profile = ProfileView(
        id="cloud",
        hash="ph",
        kind="cloud",
        version=1,
        location_policy="CLOUD_ALLOWED",
        web_mode="OFFLINE_SNAPSHOT",
        max_budgets={"medium": BudgetCaps(tools=60, tokens=40_000, wall_ms=60_000)},
        handoff_gate="operator",
        max_parallel_units=3,
    )
    req = Request(
        schema_version="1.0.0",
        request_id="REQ-PC-1",
        correlation_id="CORR-PC",
        caller="estimator",
        project_id="PRJ-1",
        package_id="SYN-P1",
        document_ids=doc_ids,
        jurisdiction_profile_id="private_us_conservative",
        deployment_profile_id="cloud",
        snapshot_id="SNAP-1",
        access=access,
        task=raw_task or task,
    )
    clock = _FixedClock()
    events = _Events()
    ctx = RunContext(
        run_id=f"RUN-PC-{tool}",
        request=req,
        specialist_id="bid_leveling",
        tool=tool,
        size="medium",
        mode="pipeline",
        access=access,
        scope_ids=scopes,
        profile=profile,
        jurisdiction=JurisdictionView(
            id="private_us_conservative",
            version="1",
            hash="jh",
            values={"bid_leveling.procurement_mode": "private"},
        ),
        rulepack=RulePackView(id="bid_leveling", version="bl-1.0.0", hash="rh", values={}),
        clock=clock,  # type: ignore[arg-type]
        budget=BudgetHandle(budget_for("medium", profile.max_budgets), clock=clock),  # type: ignore[arg-type]
        llm=None,  # type: ignore[arg-type]
        docs=docs,  # type: ignore[arg-type]
        findings=_EmptyFindings(),  # type: ignore[arg-type]
        store=None,  # type: ignore[arg-type]
        fetch=None,
        registries=None,  # type: ignore[arg-type]
        events=events,  # type: ignore[arg-type]
        blobs=_Blobs(),  # type: ignore[arg-type]
        verifier=Verifier(docs),  # type: ignore[arg-type]
        follow_up_parent=None,
        depth=0,
    )
    return ctx, events


def test_plan_core_per_bidder_units_plug_after_and_order_independence() -> None:
    spec_text = (
        "Supply 2000kW Diesel Generator 26 32 13\nSupply Enclosure & Exhaust Silencer 26 32 13\n"
    )
    add1_text = "Supersedes 26 32 13 enclosure spec with Acoustic Grade Enclosure 26 32 13"
    oe_text = (
        "Supply 2000kW Diesel Generator 26 32 13: $500,000.00\n"
        "Acoustic Grade Enclosure: $50,000.00\n"
    )
    bid_a = (
        "Vendor: AlphaPower Systems\n"
        "Price Form Addendum 1 acknowledged\n"
        "Supply 2000kW Diesel Generator 26 32 13 $400,000.00\n"
        "Stated Total: $400,000.00\n"
        "crane rigging excluded; Valid for 30 days; Delivery 20 weeks ARO.\n"
    )
    bid_b = (
        "Vendor: BetaGen Corp\n"
        "Price Form Addendum 1 acknowledged\n"
        "Supply 2000kW Diesel Generator 26 32 13 $520,000.00\n"
        "Acoustic Grade Enclosure $48,000.00\n"
        "Stated Total: $568,000.00\n"
        "Delivery 18 weeks after release.\n"
    )
    docs = _doc_repo(
        [
            ("DOC-SPEC", "SCOPE-PKG", "baseline", spec_text),
            ("DOC-ADD1", "SCOPE-PKG", "baseline", add1_text),
            ("DOC-OE", "SCOPE-PKG", "owner_estimate", oe_text),
            ("DOC-BID-A", "SCOPE-BID-A", "bid", bid_a),
            ("DOC-BID-B", "SCOPE-BID-B", "bid", bid_b),
        ]
    )

    # 1. Verify plan_core structure directly
    bids = [
        {
            "bidder_id": "BID-A",
            "scope_id": "SCOPE-BID-A",
            "company_id": "CMP-A",
            "document_ids": ["DOC-BID-A"],
            "bid_date": "2026-11-15",
            "currency": "USD",
        },
        {
            "bidder_id": "BID-B",
            "scope_id": "SCOPE-BID-B",
            "company_id": "CMP-B",
            "document_ids": ["DOC-BID-B"],
            "bid_date": "2026-11-16",
            "currency": "USD",
        },
    ]

    def _run_with_bids(bid_list: list[dict[str, Any]]) -> Any:
        task = {
            "package_id": "SYN-P1",
            "bids": bid_list,
            "item": {
                "item_id": "ITM-GEN",
                "equipment_class": "generator_diesel",
                "rating": {"value": "2000", "unit": "kW"},
                "quantity": 1,
                "spec_section": "26 32 13",
            },
            "ship_to_region": {"iso_3166_2": "US-GA", "country": "US"},
            "owner_estimate_document_id": "DOC-OE",
            "owner_estimate_class": "class_3",
            "currency_basis": "USD",
            "as_of": "2026-11-18",
        }
        spec = BidLevelingSpecialist()
        ctx, _events = _make_ctx(
            "bid_leveling.level_bids",
            task,
            docs,
            ["DOC-SPEC", "DOC-ADD1", "DOC-OE", "DOC-BID-A", "DOC-BID-B"],
            frozenset({"SCOPE-PKG", "SCOPE-BID-A", "SCOPE-BID-B"}),
        )
        # Validate CorePlan and phase isolation before running
        parsed = spec.tools["bid_leveling.level_bids"].task_model.model_validate(task)
        sess = asyncio.run(spec.pre_core("bid_leveling.level_bids", parsed, ctx))
        assert isinstance(sess, BidLevelingSession)
        plan = spec.plan_core(ctx)
        assert [p.name for p in plan.phases] == ["baseline", "bidder", "plug"]
        assert plan.phases[1].per_unit is True
        assert plan.units is not None
        assert len(plan.units) == 2
        assert "get_peer_line_stats" not in build_toolset(sess, phase="bidder")
        assert "get_peer_line_stats" in build_toolset(sess, phase="plug", include_shared=False)

        return asyncio.run(spec.run("bid_leveling.level_bids", ctx.request, ctx)), _events

    env1, ev1 = _run_with_bids(bids)
    env2, _ev2 = _run_with_bids(list(reversed(bids)))

    assert env1.status == env2.status
    assert env1.errors == []

    # Hand-recomputed vs code range for BID-A:
    # base=400k; silent enclosure P2 class_3 [-15%, +20%] of 50k -> [42500, 60000]
    # low = 442500.00, high = 460000.00; BID-B base+enclosure = 568000.00
    ranges1 = {
        f.payload["bidder_id"]: (
            Decimal(str(f.payload["leveled_low_amount"])),
            Decimal(str(f.payload["leveled_high_amount"])),
        )
        for f in env1.findings
        if f.type == "leveled_range"
    }
    ranges2 = {
        f.payload["bidder_id"]: (
            Decimal(str(f.payload["leveled_low_amount"])),
            Decimal(str(f.payload["leveled_high_amount"])),
        )
        for f in env2.findings
        if f.type == "leveled_range"
    }
    assert ranges1 == ranges2
    assert ranges1["BID-A"] == (Decimal("442500.00"), Decimal("460000.00"))
    assert ranges1["BID-B"] == (Decimal("568000.00"), Decimal("568000.00"))

    iso_events = [e for e in ev1.events if e[0] == "domain.bid_leveling.isolation_check"]
    assert len(iso_events) == 2
    assert all(e[1]["violation"] is False for e in iso_events)
    assert len([d for d in env1.depends_on if d.kind == "config"]) == 7

    # Also test baseline addendum supersession & draft_clarification_pack + BL-9 action key
    bl_ctx, _ = _make_ctx(
        "bid_leveling.build_scope_baseline",
        {
            "package_id": "SYN-P1",
            "scope_document_ids": ["DOC-SPEC", "DOC-ADD1"],
            "addenda_log": [
                {"addendum_no": 1, "document_id": "DOC-ADD1", "issued_date": "2026-11-12"}
            ],
        },
        docs,
        ["DOC-SPEC", "DOC-ADD1"],
        frozenset({"SCOPE-PKG"}),
    )
    bl_env = asyncio.run(
        BidLevelingSpecialist().run("bid_leveling.build_scope_baseline", bl_ctx.request, bl_ctx)
    )
    assert bl_env.status == "complete"
    assert any(f.payload.get("superseded_by") for f in bl_env.findings if f.type == "baseline_line")

    dr_ctx, _ = _make_ctx(
        "bid_leveling.draft_clarification_pack",
        {
            "leveling_result_id": "R-1",
            "bidder_ids": ["BID-A", "BID-B"],
            "template_set_version": "bl-clarify-1.0",
        },
        docs,
        ["DOC-SPEC"],
        frozenset({"SCOPE-PKG", "SCOPE-BID-A", "SCOPE-BID-B"}),
    )
    dr_env = asyncio.run(
        BidLevelingSpecialist().run("bid_leveling.draft_clarification_pack", dr_ctx.request, dr_ctx)
    )
    assert dr_env.status == "complete"
    assert dr_env.review.status == "REQUIRED"
    assert len([f for f in dr_env.findings if f.type == "clarification_draft"]) == 2
