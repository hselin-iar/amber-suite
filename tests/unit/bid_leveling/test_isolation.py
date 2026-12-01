"""Unit tests for BL-24 isolation monitor (DE-4 = 0) and tool safety checks."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from amber.core.agent import BudgetHandle, budget_for
from amber.core.contract.envelope import Access, Request
from amber.core.contract.events import TraceBlobRef
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.ids import evidence_id
from amber.core.contract.registries import DataClass, ErrorCode, EvidenceSide, EvidenceTier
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
    def __init__(self, entries: tuple[tuple[str, str, str], ...]) -> None:
        self._items = {
            did: (sid, "baseline" if sid == "SCOPE-PKG" else "bid", txt)
            for did, sid, txt in entries
        }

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


class _ForcedCrossScopeSpecialist(BidLevelingSpecialist):
    """Test subclass simulating a cross-bidder read inside a bidder unit before post_core."""

    async def pre_core(self, tool: str, task: Any, ctx: RunContext) -> Any:
        res = await super().pre_core(tool, task, ctx)
        if isinstance(res, BidLevelingSession):
            # Force foreign scope read inside unit BID-A -> BL-24 fires and releases 0 findings.
            res.isolation.record_access(
                "BID-A",
                scope_id="SCOPE-BID-B",
                ref_id="DOC-BID-B",
                tool_name="read_page",
            )
        return res


def test_isolation_forced_violation_fires_bl24_and_releases_zero_findings() -> None:
    repo = _FakeDocs(
        (
            ("DOC-SPEC", "SCOPE-PKG", "Supply 2000kW Generator 26 32 13"),
            ("DOC-BID-A", "SCOPE-BID-A", "Vendor: Alpha\nGenerator $400,000.00"),
            ("DOC-BID-B", "SCOPE-BID-B", "Vendor: Beta\nGenerator $500,000.00"),
        )
    )

    access = Access(roles=["estimator"], price_view=True)
    profile = ProfileView(
        id="cloud",
        hash="ph",
        kind="cloud",
        version=1,
        location_policy="CLOUD_ALLOWED",
        web_mode="OFFLINE_SNAPSHOT",
        max_budgets={"medium": BudgetCaps(tools=40, tokens=40_000, wall_ms=60_000)},
        handoff_gate="operator",
        max_parallel_units=3,
    )
    req = Request(
        schema_version="1.0.0",
        request_id="REQ-ISO-1",
        correlation_id="CORR-ISO",
        caller="estimator",
        project_id="PRJ-1",
        package_id="SYN-P1",
        document_ids=["DOC-SPEC", "DOC-BID-A", "DOC-BID-B"],
        jurisdiction_profile_id="private_us_conservative",
        deployment_profile_id="cloud",
        snapshot_id="SNAP-1",
        access=access,
        task={
            "package_id": "SYN-P1",
            "bids": [
                {
                    "bidder_id": "BID-A",
                    "scope_id": "SCOPE-BID-A",
                    "document_ids": ["DOC-BID-A"],
                    "bid_date": "2026-11-15",
                    "currency": "USD",
                },
                {
                    "bidder_id": "BID-B",
                    "scope_id": "SCOPE-BID-B",
                    "document_ids": ["DOC-BID-B"],
                    "bid_date": "2026-11-16",
                    "currency": "USD",
                },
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
        },
    )
    clock = _FixedClock()
    events = _Events()
    ctx = RunContext(
        run_id="RUN-ISO-1",
        request=req,
        specialist_id="bid_leveling",
        tool="bid_leveling.level_bids",
        size="medium",
        mode="pipeline",
        access=access,
        scope_ids=frozenset({"SCOPE-PKG", "SCOPE-BID-A", "SCOPE-BID-B"}),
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
        docs=repo,  # type: ignore[arg-type]
        findings=_EmptyFindings(),  # type: ignore[arg-type]
        store=None,  # type: ignore[arg-type]
        fetch=None,
        registries=None,  # type: ignore[arg-type]
        events=events,  # type: ignore[arg-type]
        blobs=_Blobs(),  # type: ignore[arg-type]
        verifier=Verifier(repo),  # type: ignore[arg-type]
        follow_up_parent=None,
        depth=0,
    )

    env = asyncio.run(_ForcedCrossScopeSpecialist().run("bid_leveling.level_bids", req, ctx))
    assert env.status == "blocked", env.errors
    assert env.findings == []
    assert any(e.code == ErrorCode.SCOPE_VIOLATION for e in env.errors)
    iso = [ev for ev in events.events if ev[0] == "domain.bid_leveling.isolation_check"]
    assert any(ev[1]["bidder_id"] == "BID-A" and ev[1]["violation"] is True for ev in iso)
