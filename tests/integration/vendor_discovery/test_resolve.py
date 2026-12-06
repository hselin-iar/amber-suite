from base64 import b32encode
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from amber.core.contract.registries import ErrorCode, OpenItemReason
from amber.core.contract.tasks.vendor_discovery import SourceClass
from amber.core.domain import split_name
from amber.core.store import (
    CompanyRepo,
    ScopeGuard,
    SnapshotRecord,
    SnapshotRepo,
    StoreSnapshotRegistrySource,
    open_store,
    sqlite_url,
)
from amber.core.store.repos.company_write import CompanyWriter
from amber.core.verifier import Verifier
from amber.core.wiring import Registries, StoreHandle
from amber.specialists.vendor_discovery.config import DiscoveryConfig, load_config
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "corroborated",
        "domain_only",
        "name_only",
        "unverified_domain",
        "foreign_snapshot",
        "stored_maker",
    ],
)
async def test_find_vendors_resolves_maker_from_verified_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    name = "Synthetic Switch Works"
    domain = "synthetic.example"
    need: dict[str, object] = {
        "kind": "PRODUCT_CLASS",
        "equipment_class": "ats",
        "scope_summary": "Transfer switches",
    }
    if case == "stored_maker":
        need["maker_company_id"] = "SYN-MAKER-COMPANY"
    elif case != "domain_only":
        need["maker_entity_text"] = name
    if case != "name_only":
        need["maker_domain"] = domain
    task = {
        "need": need,
        "region": {"anchor": {"country": "US", "iso_3166_2": "US-VA"}},
        "roles": ["AUTHORIZED_DISTRIBUTOR"],
        "target_count": 1,
        "source_classes": ["REGISTRY_IDENTITY"],
    }
    harness = make_context(task)
    base_config = load_config(Path("config"))
    source_id = "sam_entity"
    source = base_config.sources["synthetic_vendor_discovery"].model_copy(
        update={"source_class": SourceClass.REGISTRY_FEDERAL, "rank": 1, "family": "sam"}
    )

    def config_for_test(_root: Path) -> DiscoveryConfig:
        return base_config.model_copy(update={"sources": {source_id: source}})

    monkeypatch.setattr(
        "amber.specialists.vendor_discovery.specialist.load_config", config_for_test
    )
    row = {
        "snapshot_id": "SYN-OTHER-SNAPSHOT" if case == "foreign_snapshot" else "SYN-SNAPSHOT",
        "record_ref": "SYN-MAKER",
        "content_hash": "sha256:synthetic-maker",
        "legal_name": name,
        "domain": domain,
        "scheme": "UEI",
        "number": "SYN123456789",
    }
    verified_fields = {**row, "domain": "other.example"} if case == "unverified_domain" else row
    registries = Mock(sources=Mock(return_value=[source_id]), query=AsyncMock(return_value=[row]))
    llm = Mock()
    store = await open_store(sqlite_url(tmp_path / "maker.db"))
    try:
        if case == "stored_maker":
            writer = CompanyWriter(store)
            await writer.write_all(
                writer.mint_op(
                    company_id="SYN-MAKER-COMPANY", legal_name=name, created_at=harness.clock.now()
                )
            )
        guard = ScopeGuard.for_run({SCOPE_A}, harness.ctx.access)
        ctx = replace(
            harness.ctx,
            specialist_id="vendor_discovery",
            tool="vendor_discovery.find_vendors",
            scope_ids=frozenset({SCOPE_A}),
            store=StoreHandle(store, guard, SCOPE_A),
            registries=registries,
            verifier=Verifier(None, manifest={row["content_hash"]: verified_fields}),
            llm=llm,
            fetch=None,
            request=harness.ctx.request.model_copy(
                update={"document_ids": [], "snapshot_id": "SYN-SNAPSHOT"}
            ),
        )
        outcome = await VendorDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
        matches = [
            item for item in outcome.findings if item.type == "vendor_discovery.entity_resolved"
        ]
        owner = CompanyRepo(store).by_identifier("UEI", "", row["number"])
        assert outcome.status == "abstained"
        assert [error.code for error in outcome.errors] == [ErrorCode.INSUFFICIENT_EVIDENCE]
        if case in {"corroborated", "domain_only"}:
            (maker,) = matches
            assert owner
            assert maker.payload["company_id"] == owner
            digest_input = split_name(name).core if case == "corroborated" else domain
            digest = b32encode(sha256(digest_input.encode()).digest()).decode()[:12]
            assert maker.payload["record_ref"] == f"MK-{digest}"
            assert maker.payload["matched_via"] == "name_corroborated"
            assert domain in {
                e.quote for e in outcome.evidence if e.evidence_id in maker.evidence_ids
            }
            assert not outcome.open_items
        else:
            assert not matches
            assert owner is None
            if case in {"name_only", "unverified_domain"}:
                (possible,) = outcome.findings
                assert possible.type == "vendor_discovery.match_candidates"
                assert possible.payload["reason"] == "uncorroborated"
                (open_item,) = outcome.open_items
                assert open_item.reason_code == OpenItemReason.POSSIBLE_MATCH
                assert open_item.blocking is False
            else:
                assert not outcome.findings
                assert not outcome.open_items
        assert all(e.verified for e in outcome.evidence)
        assert not any(f.payload.get("role") == "AUTHORIZED_DISTRIBUTOR" for f in outcome.findings)
        if case == "stored_maker":
            registries.query.assert_not_awaited()
            assert any(
                check.check_id == "VD-MAKER-STORE" and check.result == "pass"
                for check in outcome.checks_run
            )
            assert not any(
                check.check_id == "A3-H4" and check.result == "pass" for check in outcome.checks_run
            )
        elif case == "domain_only":
            registries.query.assert_awaited_once_with(
                source_id, {"snapshot_id": "SYN-SNAPSHOT", "domain": domain}
            )
        else:
            registries.query.assert_awaited_once_with(
                source_id, {"snapshot_id": "SYN-SNAPSHOT", "name": name}
            )
        llm.chat.assert_not_called()
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_resolve_and_find_ignore_snapshots_owned_by_other_sources(tmp_path: Path) -> None:
    task = {
        "records": [
            {
                "record_ref": "SYN-BID-MULTI",
                "surface_name": "Synthetic Supply",
                "identifiers": [{"scheme": "UEI", "value": "SYN123456789"}],
                "source_ref": {"document_id": DOC_A, "locator": {"page": 1, "bbox": None}},
            }
        ],
    }
    harness = make_context(task)
    fields = {
        "legal_name": "Synthetic Supply",
        "scheme": "UEI",
        "number": "SYN123456789",
        "status": "active",
    }
    row = {
        **fields,
        "snapshot_id": "SYN-SNAPSHOT",
        "record_ref": "SYN-ROW",
        "content_hash": "sha256:synthetic-row",
    }
    store = await open_store(sqlite_url(tmp_path / "multi_source.db"))
    try:
        await SnapshotRepo(store).add(
            SnapshotRecord(
                snapshot_id="SYN-SNAPSHOT",
                created_at=harness.clock.now(),
                manifest={"source_id": "synthetic_vendor_discovery", "records": [row]},
            )
        )
        registries = Registries(
            {
                "sam_entity": StoreSnapshotRegistrySource(store, source_id="sam_entity"),
                "synthetic_vendor_discovery": StoreSnapshotRegistrySource(
                    store, source_id="synthetic_vendor_discovery"
                ),
                "usaspending_recipients": StoreSnapshotRegistrySource(
                    store, source_id="usaspending_recipients"
                ),
            }
        )
        guard = ScopeGuard.for_run({SCOPE_A}, harness.ctx.access)
        ctx = replace(
            harness.ctx,
            specialist_id="vendor_discovery",
            tool="vendor_discovery.resolve_entity",
            scope_ids=frozenset({SCOPE_A}),
            store=StoreHandle(store, guard, SCOPE_A),
            registries=registries,
            verifier=Verifier(None, manifest={"sha256:synthetic-row": fields}),
            llm=Mock(),
            request=harness.ctx.request.model_copy(
                update={"snapshot_id": "SYN-SNAPSHOT", "document_ids": [DOC_A]}
            ),
        )
        outcome = await VendorDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
        assert outcome.status == "complete", outcome.errors
        (finding,) = outcome.findings
        assert finding.type == "vendor_discovery.entity_resolved"
        assert finding.payload["legal_name"] == "Synthetic Supply"
        assert all(ev.verified for ev in outcome.evidence)
    finally:
        await store.stop()
        store.close()
