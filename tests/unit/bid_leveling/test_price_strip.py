"""Unit tests for PRICE_FIELDS redaction, price-tagged evidence, and blobs (DOC3 §P.5, row 7)."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from amber.core.agent import BudgetHandle, budget_for
from amber.core.contract import PRICE_FIELDS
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
from amber.core.store import REDACTED, ScopeGuard, redact_envelope
from amber.core.verifier import Verifier
from amber.specialists.bid_leveling import BidLevelingSpecialist


class _FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 11, 20, 10, 0, tzinfo=UTC)

    def today(self) -> date:
        return date(2026, 11, 20)


@dataclass
class _BlobLog:
    items: list[tuple[bytes, DataClass]]

    def __init__(self) -> None:
        self.items = []

    def put(self, data: bytes, *, data_class: DataClass) -> TraceBlobRef:
        self.items.append((data, data_class))
        return TraceBlobRef(
            ref=f"TB-{len(self.items)}",
            sha256=hashlib.sha256(data).hexdigest(),
            bytes=len(data),
            data_class=data_class,
        )

    def get(self, ref: str) -> bytes:
        idx = int(ref.split("-")[1]) - 1
        return self.items[idx][0]


class _Events:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def emit(self, kind: str, payload: Any, /) -> None:
        self.events.append((kind, dict(payload)))


class _EmptyFindings:
    def get(self, finding_id: str) -> Any:
        raise KeyError(finding_id)

    def for_result(self, result_id: str) -> list[Any]:
        return []


class _FakeDocs:
    def __init__(self, docs_spec: list[tuple[str, str, str, str]]) -> None:
        self._items = {did: (sid, dt, txt) for did, sid, dt, txt in docs_spec}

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
        sid, dt, txt = self._items[document_id]
        del sid, dt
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


def _make_doc_repo(docs_spec: list[tuple[str, str, str, str]]) -> _FakeDocs:
    return _FakeDocs(docs_spec)


def _ctx_for(
    tool: str,
    task: dict[str, Any],
    doc_ids: list[str],
    docs: _FakeDocs,
    scopes: frozenset[str],
    *,
    price_view: bool = True,
) -> tuple[RunContext, _BlobLog]:
    access = Access(roles=["estimator"], price_view=price_view)
    profile = ProfileView(
        id="cloud",
        hash="ph",
        kind="cloud",
        version=1,
        location_policy="CLOUD_ALLOWED",
        web_mode="OFFLINE_SNAPSHOT",
        max_budgets={
            "small": BudgetCaps(tools=20, tokens=20_000, wall_ms=60_000),
            "medium": BudgetCaps(tools=40, tokens=40_000, wall_ms=60_000),
        },
        handoff_gate="operator",
        max_parallel_units=3,
    )
    req = Request(
        schema_version="1.0.0",
        request_id=f"REQ-PS-{tool}",
        correlation_id="CORR-PS",
        caller="estimator",
        project_id="PRJ-1",
        package_id="SYN-P1",
        document_ids=doc_ids,
        jurisdiction_profile_id="private_us_conservative",
        deployment_profile_id="cloud",
        snapshot_id="SNAP-1",
        access=access,
        task=task,
    )
    blobs = _BlobLog()
    clock = _FixedClock()
    sz = "small" if tool != "bid_leveling.level_bids" else "medium"
    ctx = RunContext(
        run_id=f"RUN-PS-{tool}",
        request=req,
        specialist_id="bid_leveling",
        tool=tool,
        size=sz,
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
        budget=BudgetHandle(budget_for(sz, profile.max_budgets), clock=clock),  # type: ignore[arg-type]
        llm=None,  # type: ignore[arg-type]
        docs=docs,  # type: ignore[arg-type]
        findings=_EmptyFindings(),  # type: ignore[arg-type]
        store=None,  # type: ignore[arg-type]
        fetch=None,
        registries=None,  # type: ignore[arg-type]
        events=_Events(),  # type: ignore[arg-type]
        blobs=blobs,  # type: ignore[arg-type]
        verifier=Verifier(docs),  # type: ignore[arg-type]
        follow_up_parent=None,
        depth=0,
    )
    return ctx, blobs


def test_price_strip() -> None:
    spec_text = "Supply 2000kW Diesel Generator 26 32 13\nSupply Automatic Transfer Switch 26 36 00"
    bid_a_text = (
        "Vendor: AlphaPower Systems\n"
        "Price Form Addendum 1 acknowledged\n"
        "Supply 2000kW Diesel Generator 26 32 13 $450,000.00\n"
        "Stated Total: $450,000.00\n"
    )
    docs = _make_doc_repo(
        [
            ("DOC-SPEC", "SCOPE-PKG", "baseline", spec_text),
            ("DOC-BID-A", "SCOPE-BID-A", "bid", bid_a_text),
        ]
    )
    spec = BidLevelingSpecialist()

    # 1. build_scope_baseline emits internal blobs only and zero price fields
    bl_ctx, bl_blobs = _ctx_for(
        "bid_leveling.build_scope_baseline",
        {"package_id": "SYN-P1", "scope_document_ids": ["DOC-SPEC"]},
        ["DOC-SPEC"],
        docs,
        frozenset({"SCOPE-PKG"}),
        price_view=True,
    )
    bl_env = asyncio.run(spec.run("bid_leveling.build_scope_baseline", bl_ctx.request, bl_ctx))
    assert bl_env.status == "complete", bl_env.errors
    assert all(dc == DataClass.INTERNAL for _, dc in bl_blobs.items)

    # 2. level_bids records DataClass.PRICE blobs & evidence, stripped for viewer lacking price_view
    lvl_task = {
        "package_id": "SYN-P1",
        "bids": [
            {
                "bidder_id": "BID-A",
                "scope_id": "SCOPE-BID-A",
                "company_id": "CMP-A",
                "document_ids": ["DOC-BID-A"],
                "bid_date": "2026-11-15",
                "currency": "USD",
            }
        ],
        "item": {
            "item_id": "ITM-GEN",
            "equipment_class": "generator_diesel",
            "rating": {"value": "2000", "unit": "kW"},
            "quantity": 1,
            "spec_section": "26 32 13",
        },
        "ship_to_region": {"iso_3166_2": "US-GA", "country": "US"},
        "currency_basis": "USD",
    }
    lvl_ctx, lvl_blobs = _ctx_for(
        "bid_leveling.level_bids",
        lvl_task,
        ["DOC-SPEC", "DOC-BID-A"],
        docs,
        frozenset({"SCOPE-PKG", "SCOPE-BID-A"}),
        price_view=True,
    )
    lvl_env = asyncio.run(spec.run("bid_leveling.level_bids", lvl_ctx.request, lvl_ctx))
    assert lvl_env.errors == []
    assert any(dc == DataClass.PRICE for _, dc in lvl_blobs.items)
    assert any(ev.data_class == "price" for ev in lvl_env.evidence)

    no_pv_guard = ScopeGuard.for_run(
        ["SCOPE-PKG", "SCOPE-BID-A"], Access(roles=["viewer"], price_view=False)
    )
    stripped = redact_envelope(no_pv_guard, lvl_env)

    for f in stripped.findings:
        pf_spec = PRICE_FIELDS[f.type]
        for key in pf_spec.payload_fields:
            if "." in key:
                from typing import cast

                node: Any = f.payload
                for part in key.split("."):
                    node = cast(dict[str, Any], node).get(part) if isinstance(node, dict) else None
                assert node in (None, REDACTED)
            elif key in f.payload:
                assert f.payload[key] in (None, REDACTED)
        for val in f.values:
            if val.field in pf_spec.value_fields:
                assert val.value is None
                assert val.status == "missing"

    raw_json = stripped.model_dump_json()
    assert "450,000" not in raw_json
    assert "450000" not in raw_json

    ev_by_id: dict[str, Evidence] = {ev.evidence_id: ev for ev in stripped.evidence}
    for f in stripped.findings:
        if PRICE_FIELDS[f.type].evidence_quotes:
            for eid in f.evidence_ids:
                assert ev_by_id[eid].quote == REDACTED
