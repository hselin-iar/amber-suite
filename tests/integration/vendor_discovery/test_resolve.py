from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from amber.core.store import CompanyRepo, ScopeGuard, open_store, sqlite_url
from amber.core.store.repos.company_write import CompanyWriter
from amber.core.verifier import Verifier
from amber.core.wiring import StoreHandle
from amber.specialists.vendor_discovery.specialist import VendorDiscoverySpecialist
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context

IDENTITY_CASES: list[tuple[list[str], list[list[str]], bool]] = [
    (["Synthetic Supply", "Synthetic Supply"], [[], []], False),
    (["Bidder Trade Name"], [["name"]], False),
    (["Synthetic Supply"], [], True),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("names", "differences", "conflicting"),
    IDENTITY_CASES,
    ids=["two_records_one_company", "stated_difference_reported", "conflicting_registry_rows"],
)
async def test_resolve_and_recheck_exact_registry_identity(
    tmp_path: Path, names: list[str], differences: list[list[str]], conflicting: bool
) -> None:
    task = {
        "records": [
            {
                "record_ref": f"SYN-BID-{index}",
                "surface_name": name,
                "identifiers": [{"scheme": "UEI", "value": "SYN123456789"}],
                "source_ref": {"document_id": DOC_A, "locator": {"page": 1, "bbox": None}},
            }
            for index, name in enumerate(names)
        ],
    }
    harness = make_context(task)
    fields = {
        "legal_name": "Synthetic Supply",
        "scheme": "UEI",
        "number": "SYN123456789",
        "status": "active",
    }
    source = "synthetic_vendor_discovery"
    row = {
        **fields,
        "snapshot_id": "SYN-SNAPSHOT",
        "record_ref": "SYN-ROW",
        "content_hash": "sha256:synthetic-row",
    }
    other = {
        **row,
        "legal_name": "Synthetic Other Company",
        "record_ref": "SYN-OTHER-ROW",
        "content_hash": "sha256:synthetic-other-row",
    }
    registries = Mock(
        sources=Mock(return_value=[source]),
        query=AsyncMock(return_value=[row, other] if conflicting else [row]),
    )
    llm = Mock()
    store = await open_store(sqlite_url(tmp_path / "identity.db"))
    try:
        guard = ScopeGuard.for_run({SCOPE_A}, harness.ctx.access)
        ctx = replace(
            harness.ctx,
            specialist_id="vendor_discovery",
            tool="vendor_discovery.resolve_entity",
            scope_ids=frozenset({SCOPE_A}),
            store=StoreHandle(store, guard, SCOPE_A),
            registries=registries,
            verifier=Verifier(
                None, manifest={"sha256:synthetic-row": fields, "sha256:synthetic-other-row": other}
            ),
            llm=llm,
            request=harness.ctx.request.model_copy(
                update={"snapshot_id": "SYN-SNAPSHOT", "document_ids": [DOC_A]}
            ),
        )
        specialist = VendorDiscoverySpecialist()
        envelope = await specialist.run(ctx.tool, ctx.request, ctx)
        if conflicting:
            assert envelope.status == "needs_human", envelope.errors
            (finding,) = envelope.findings
            assert finding.type == "vendor_discovery.identity_conflict"
            assert finding.payload["conflict_kind"] == "multiple_registry_records"
            assert len(envelope.open_items) == 1
            assert envelope.open_items[0].finding_ids == [finding.finding_id]
            assert CompanyRepo(store).by_identifier("UEI", "", "SYN123456789") is None
            assert {e.quote for e in envelope.evidence} >= {
                "Synthetic Supply",
                "Synthetic Other Company",
            }
            assert all(e.verified for e in envelope.evidence)
            llm.chat.assert_not_called()
            return
        assert envelope.status == "complete", envelope.errors
        payloads = [finding.payload for finding in envelope.findings]
        assert [item["surface_name"] for item in payloads] == names
        assert [item["legal_name"] for item in payloads] == ["Synthetic Supply"] * len(names)
        assert [item["stated_differences"] for item in payloads] == differences
        company_ids = {str(item["company_id"]) for item in payloads}
        assert len(company_ids) == 1
        company_id = company_ids.pop()
        company = CompanyRepo(store).get(company_id)
        assert company is not None
        assert company.legal_name == "Synthetic Supply"
        assert envelope.evidence
        assert all(item.verified for item in envelope.evidence)
        await CompanyWriter(store).add_site(
            site_id="SYN-REGISTERED",
            company_id=company_id,
            kind="registered",
            postal_code="20101",
        )
        changed = {
            **row,
            "legal_name": "Synthetic Supply West",
            "status": "INACTIVE_PER_REGISTRY",
            "postal_code": "20102",
            "content_hash": "sha256:renamed",
        }
        registries.query.return_value = [changed]
        recheck = replace(
            ctx,
            tool="vendor_discovery.recheck_entities",
            verifier=Verifier(None, manifest={"sha256:renamed": changed}),
            request=ctx.request.model_copy(
                update={
                    "task": {
                        "company_ids": [company_id],
                        "checks": ["NAME", "STATUS", "ADDRESS"],
                    }
                }
            ),
        )
        checked = await specialist.run(recheck.tool, recheck.request, recheck)
        assert checked.status == "complete", checked.errors
        change, inactive = checked.findings
        assert change.payload["before"] == {
            "name": "Synthetic Supply",
            "status": "STATUS_UNKNOWN",
            "address": "20101",
        }
        assert change.payload["after"] == {
            "name": "Synthetic Supply West",
            "status": "INACTIVE_PER_REGISTRY",
            "address": "20102",
        }
        assert inactive.type == "vendor_discovery.inactive_entity"
        assert inactive.payload["company_id"] == company_id
        assert inactive.payload["status_text"] == "INACTIVE_PER_REGISTRY"
        assert inactive.evidence_ids == [
            item.evidence_id for item in checked.evidence if item.quote == "INACTIVE_PER_REGISTRY"
        ]
        assert checked.evidence
        assert all(item.verified for item in checked.evidence)
        assert CompanyRepo(store).get(company_id) == company
        unverified = replace(ctx, verifier=Verifier(None))
        refused = await specialist.run(unverified.tool, unverified.request, unverified)
        assert refused.status == "abstained"
        assert not refused.findings
        assert not refused.evidence
        llm.chat.assert_not_called()
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("postal_code", [None, "20101"])
async def test_resolve_snapshot_name_requires_corroboration(
    tmp_path: Path, postal_code: str | None
) -> None:
    task = {
        "jurisdiction_hint": "us_va",
        "records": [
            {
                "record_ref": "SYN-RECORD",
                "surface_name": "Synthetic Supply",
                "postal_code": postal_code,
                "source_ref": {"document_id": DOC_A, "locator": {"page": 1, "bbox": None}},
            }
        ],
    }
    harness = make_context(task)
    row = {
        "legal_name": "Synthetic Supply",
        "scheme": "SOS",
        "jurisdiction": "us_va",
        "number": "SYN-123",
        "postal_code": "20101",
        "snapshot_id": "SYN-SNAPSHOT",
        "record_ref": "SYN-ROW",
        "content_hash": "sha256:synthetic-row",
    }
    source = "synthetic_vendor_discovery"
    registries = Mock(sources=Mock(return_value=[source]), query=AsyncMock(return_value=[row]))
    llm = Mock()
    store = await open_store(sqlite_url(tmp_path / "name.db"))
    try:
        guard = ScopeGuard.for_run({SCOPE_A}, harness.ctx.access)
        ctx = replace(
            harness.ctx,
            specialist_id="vendor_discovery",
            tool="vendor_discovery.resolve_entity",
            scope_ids=frozenset({SCOPE_A}),
            store=StoreHandle(store, guard, SCOPE_A),
            registries=registries,
            verifier=Verifier(None, manifest={"sha256:synthetic-row": row}),
            llm=llm,
            request=harness.ctx.request.model_copy(
                update={"snapshot_id": "SYN-SNAPSHOT", "document_ids": [DOC_A]}
            ),
        )
        outcome = await VendorDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
        assert not outcome.errors
        (finding,) = outcome.findings
        assert outcome.evidence
        assert all(item.verified for item in outcome.evidence)
        if postal_code:
            assert finding.type == "vendor_discovery.entity_resolved"
            assert finding.payload["matched_via"] == "name_corroborated"
            assert CompanyRepo(store).get(str(finding.payload["company_id"])) is not None
        else:
            assert finding.type == "vendor_discovery.match_candidates"
            assert finding.payload["reason"] == "uncorroborated"
            assert "company_id" not in finding.payload
        registries.query.assert_awaited_once_with(
            source,
            {"snapshot_id": "SYN-SNAPSHOT", "jurisdiction": "us_va", "name": "Synthetic Supply"},
        )
        llm.chat.assert_not_called()
    finally:
        await store.stop()
        store.close()
