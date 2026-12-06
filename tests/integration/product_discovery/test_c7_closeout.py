"""Pipeline-mode verification for C7 product discovery closeout items (#41 / #71)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import insert

from amber.core.contract import (
    Access,
    Confidence,
    Envelope,
    ErrorCode,
    Evidence,
    EvidenceSide,
    FetchReceipt,
    Finding,
    Locator,
    ResultId,
    Review,
    RunInfo,
    SpecialistRef,
)
from amber.core.fetch.gateway import FetchedPage, Hit, SearchResponse
from amber.core.fetch.receipts import ReceiptCheck
from amber.core.store import (
    ResultRepo,
    ScopeGuard,
    SnapshotRecord,
    SnapshotRepo,
    open_store,
    sqlite_url,
)
from amber.core.store.schema_compliance import compliance_requirement, compliance_requirement_set
from amber.core.wiring import StoreHandle
from amber.specialists.product_discovery import ProductDiscoverySpecialist
from tests.integration.toy.toy import DOC_A, DOC_B, SCOPE_A, SCOPE_B, make_context


async def _seed_compliance_set(
    store_path: Path,
    *,
    scope_id: str,
    requirement_set_id: str,
    req_evidence: Evidence,
    parameter: str = "voltage",
    value: str = "460",
    unit: str = "V",
) -> None:
    store = await open_store(sqlite_url(store_path))
    try:
        guard = ScopeGuard.for_run([scope_id], Access(roles=[], price_view=False))
        now = datetime(2026, 12, 1, tzinfo=UTC)
        finding = Finding(
            finding_id="F-SYN-SET-REQ",
            subject_key="SYN-SET-REQ",
            type="requirement_record",
            statement="Voltage shall be at least 460 V.",
            severity="info",
            confidence=Confidence(
                band="high", kind="extraction", calibration="uncalibrated", method="fixture"
            ),
            evidence_ids=[req_evidence.evidence_id],
            payload={
                "requirement_id": "REQ-SET-VOLT",
                "requirement_set_id": requirement_set_id,
                "parameter": parameter,
                "status": "active",
                "operator": "ge",
                "unit": unit,
                "value": value,
                "obligation": "required",
                "must_check": True,
            },
        )
        env = Envelope(
            schema_version="1.0",
            request_id="REQ-COMP",
            correlation_id="COR-COMP",
            result_id=ResultId("R-SYN-COMP-SET"),
            specialist=SpecialistRef(id="spec_submittal_compliance", version="0.1.0"),
            model_runtime=None,
            status="complete",
            summary="Requirement set extracted.",
            findings=[finding],
            evidence=[req_evidence],
            open_items=[],
            handoff_requests=[],
            assumptions=[],
            checks_run=[],
            depends_on=[],
            as_of=None,
            valid_until=None,
            created_at=now,
            review=Review(status="NOT_REQUIRED", reviewer_role=None),
            errors=[],
            run=RunInfo(
                run_id="RUN-COMP",
                prompt_version="v1",
                rule_pack_version="1",
                egress_log_ref=None,
                mode="pipeline",
                budget_used={},
                duration_ms=1,
                cost_estimate=None,
                profile_hash="h",
                weights_sha256=None,
                capability_downgrade=False,
                reviewer_same_family=False,
            ),
        )
        await ResultRepo(store).save(guard, scope_id, env)
        await store.write(
            lambda conn: (
                conn.execute(
                    insert(compliance_requirement_set).values(
                        scope_id=scope_id,
                        requirement_set_id=requirement_set_id,
                        result_id=env.result_id,
                        source_doc_hashes={},
                        precedence_hash="p",
                        dictionary_version="d",
                        rule_pack_version="r",
                        equipment_class="ats",
                        item_id="ITEM-1",
                        freshness="fresh",
                        created_at=now,
                    )
                ),
                conn.execute(
                    insert(compliance_requirement).values(
                        scope_id=scope_id,
                        requirement_set_id=requirement_set_id,
                        requirement_id="REQ-SET-VOLT",
                        finding_id=finding.finding_id,
                        record=finding.payload,
                        status="active",
                        safety_class=False,
                        must_check=True,
                        parameter=parameter,
                        section="26 36 00",
                        article="2.02",
                    )
                ),
            )
        )
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("set_scope", [SCOPE_A, SCOPE_B])
async def test_set_only_compliance_lookup_is_scope_checked_and_verified(
    monkeypatch: pytest.MonkeyPatch, set_scope: str
) -> None:
    maker_page = "Maker: Synthetic Switch Works, Catalog No.: SYN-A100\nvoltage: 480 V"
    spec_text = "Voltage shall be at least 460 V."
    task: dict[str, Any] = {
        "item_id": "ITEM-1",
        "equipment_class": "ats",
        "requirement_set_id": "RS-SETONLY",
        "reason": "DEVIATION_FOUND",
        "unmet_requirement_ids": ["REQ-SET-VOLT"],
        "origin_finding_ids": [],
        "requested_followups": ["LEAD_TIME", "SUPPLIERS"],
        "constraints": {
            "quantity": 2,
            "destination_region": {"country": "US", "iso_3166_2": "US-VA"},
        },
    }
    harness = make_context(
        task, texts={DOC_A: (SCOPE_A, maker_page), DOC_B: (set_scope, spec_text)}
    )
    req_ev = harness.ctx.docs.cite(
        DOC_B,
        Locator(page=1, bbox=None, char_span=(0, len(spec_text))),
        spec_text,
        side=EvidenceSide.REQUIREMENT,
    ).model_copy(update={"verified": True})

    url = "https://example.com/synthetic"
    receipt = FetchReceipt(
        receipt_id="SYN-RECEIPT",
        url=url,
        final_url=url,
        http_status=200,
        fetched_at=harness.clock.now(),
        content_hash="synthetic-hash",
        warc_record_id="SYN-WARC",
        provider="snapshot",
        terms_decision="allowed",
        liveness_checked_at=None,
    )
    provider = Mock(
        maker_domains=Mock(return_value=frozenset({"example.com"})),
        search_snapshot=AsyncMock(
            return_value=SearchResponse(
                query_hash="synthetic-query",
                provider="snapshot",
                result_count=1,
                hits=[Hit(hit_id="SYN-HIT", snapshot_page_id="SYN-PAGE", title="T", url=url)],
            )
        ),
        fetch=AsyncMock(
            return_value=FetchedPage(
                receipt=receipt,
                document_id=DOC_A,
                content_type="text/html",
                page_count=1,
                links=[],
                robots="allowed",
            )
        ),
        check_receipt=Mock(return_value=ReceiptCheck(valid=True)),
    )
    original_cite = harness.ctx.docs.cite

    def web_cite(_reader: object, doc: str, loc: Locator, quote: str, **_opts: object) -> Evidence:
        ev = original_cite(doc, loc, quote)
        return (
            ev.model_copy(update={"fetch_receipt_id": receipt.receipt_id, "url": url})
            if doc == DOC_A
            else ev
        )

    monkeypatch.setattr(type(harness.ctx.docs), "cite", web_cite)

    with TemporaryDirectory(prefix="amber-pd-setonly-") as directory:
        db_path = Path(directory) / "pd.db"
        await _seed_compliance_set(
            db_path, scope_id=set_scope, requirement_set_id="RS-SETONLY", req_evidence=req_ev
        )
        store = await open_store(sqlite_url(db_path))
        try:
            await SnapshotRepo(store).add(
                SnapshotRecord(
                    "SYN-SNAPSHOT",
                    harness.clock.now(),
                    {
                        "pages": [
                            {
                                "page_id": "SYN-PAGE",
                                "url": url,
                                "content_hash": receipt.content_hash,
                                "warc_record_id": receipt.warc_record_id,
                            }
                        ]
                    },
                )
            )
            guard = ScopeGuard.for_run(frozenset({SCOPE_A}), harness.ctx.access)
            ctx = replace(
                harness.ctx,
                scope_ids=frozenset({SCOPE_A}),
                fetch=provider,
                specialist_id="product_discovery",
                tool="product_discovery.find_alternatives",
                request=harness.ctx.request.model_copy(
                    update={"snapshot_id": "SYN-SNAPSHOT", "document_ids": []}
                ),
                store=StoreHandle(store, guard, SCOPE_A),
            )
            env = await ProductDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
        finally:
            await store.stop()
            store.close()

    if set_scope == SCOPE_B:
        assert env.status == "blocked"
        assert any(err.code == ErrorCode.SCOPE_VIOLATION for err in env.errors)
        assert not env.findings
        return

    assert env.status == "partial", env.errors
    (cell,) = [f for f in env.findings if f.type == "product_discovery.matrix_cell"]
    assert cell.payload["status"] == "MET_BY_EVIDENCE"
    assert req_ev.evidence_id in cell.evidence_ids
    assert all(ev.verified for ev in env.evidence)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "header",
    [
        "Maker: Synthetic Switch Works, Catalog No.: SYN-A100",
        "Mfr: Synthetic Switch Works\nPart Number: SYN-A100/B",
        "Brand: Synthetic Switch Works | Ordering Code: SYN_A100",
    ],
)
async def test_resolve_product_supports_alternate_and_multiline_identity_formats(
    monkeypatch: pytest.MonkeyPatch, header: str
) -> None:
    model = header.split(":")[-1].strip()
    task: dict[str, Any] = {
        "equipment_class": "ats",
        "mentions": [
            {
                "mention_id": "M-1",
                "source_ref": {"document_id": DOC_B, "locator": {"page": 1, "bbox": None}},
            }
        ],
        "datasheet_document_ids": [DOC_A],
    }
    harness = make_context(
        task,
        texts={DOC_B: (SCOPE_A, header), DOC_A: (SCOPE_A, header)},
    )
    original_cite = harness.ctx.docs.cite

    def cite(
        _reader: object, doc: str, loc: Locator, quote: str | None = None, **_opts: object
    ) -> Evidence:
        return original_cite(doc, loc, quote if quote is not None else header)

    monkeypatch.setattr(type(harness.ctx.docs), "cite", cite)
    ctx = replace(
        harness.ctx,
        specialist_id="product_discovery",
        tool="product_discovery.resolve_product",
        request=harness.ctx.request.model_copy(update={"document_ids": [DOC_B, DOC_A]}),
    )
    env = await ProductDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
    assert env.status == "complete", env.errors
    (ident,) = [f for f in env.findings if f.type == "product_discovery.specified_product_identity"]
    assert ident.payload["maker_text"] == "Synthetic Switch Works"
    assert ident.payload["model_text"] == model
    assert ident.payload["identity_status"] == "VERIFIED_USER_DOCUMENT"
    assert all(ev.verified for ev in env.evidence)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("spec_line", "datasheet_line", "expected_status"),
    [
        (
            "Real Power shall be at least 500 kW at ISO 8528-1 ESP.",
            "real_power: 520 kW (ISO 8528-1 PRP)",
            "CONFLICT_CONDITION",
        ),
        (
            "Real Power shall be at least 500 kW at ISO 8528-1 ESP, 0.8 pf, 40 deg C ambient.",
            "real_power: 520 kW (ISO 8528-1 ESP, 0.8 pf, 40 C ambient)",
            "MET_BY_EVIDENCE",
        ),
        (
            "Capacity shall be at least 700 kW at standard rating conditions.",
            "capacity: 750 kW (standard rating conditions)",
            "MET_BY_EVIDENCE",
        ),
    ],
)
async def test_compare_candidates_extracts_and_compares_structured_conditions(
    spec_line: str, datasheet_line: str, expected_status: str
) -> None:
    spec_text = f"SECTION 26 32 13\nPART 2 - PRODUCTS\n2.01 GENERATORS\n{spec_line}"
    maker_page = f"Manufacturer: Synthetic Power Works Model: GEN-500\n{datasheet_line}"
    task: dict[str, Any] = {
        "item_id": "ITEM-COND",
        "equipment_class": "generator_diesel",
        "spec_ref": {"document_id": DOC_B, "section": "26 32 13", "articles": ["2.01"]},
        "reason": "LATE",
        "candidates": [
            {
                "maker_text": "Synthetic Power Works",
                "model_text": "GEN-500",
                "datasheet_document_id": DOC_A,
            }
        ],
    }
    harness = make_context(task, texts={DOC_B: (SCOPE_A, spec_text), DOC_A: (SCOPE_A, maker_page)})
    ctx = replace(
        harness.ctx,
        specialist_id="product_discovery",
        tool="product_discovery.compare_candidates",
        request=harness.ctx.request.model_copy(update={"document_ids": [DOC_B, DOC_A]}),
    )
    env = await ProductDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
    (cell,) = [f for f in env.findings if f.type == "product_discovery.matrix_cell"]
    assert cell.payload["status"] == expected_status
    assert all(ev.verified for ev in env.evidence)
    if expected_status == "CONFLICT_CONDITION":
        assert any(item.reason_code == "CONDITION_MISMATCH" for item in env.open_items)
        assert any(
            f.type == "product_discovery.evidence_conflict" and f.payload["kind"] == "CONDITION"
            for f in env.findings
        )
    else:
        assert not env.open_items
