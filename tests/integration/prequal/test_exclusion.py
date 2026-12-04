import json
from dataclasses import replace
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from amber.core.contract.tasks.prequal import CriterionTemplate, TradeScope
from amber.core.store import ScopeGuard, open_store, sqlite_url
from amber.core.store.schema import metadata
from amber.core.verifier import Verifier
from amber.core.wiring import Registries, StoreHandle
from amber.specialists.prequal.adapters.base import SnapshotManifest
from amber.specialists.prequal.adapters.sam_exclusions import SamExclusionSnapshot
from amber.specialists.prequal.domain.criteria_hash import criteria_set_hash
from amber.specialists.prequal.models import CriteriaSet
from amber.specialists.prequal.pipeline import (
    StoredExpiryFacts,
    assessment_repo,
    recheck_saved_evaluations,
)
from amber.specialists.prequal.repo import PrequalRepo
from amber.specialists.prequal.specialist import PrequalSpecialist
from tests.integration.toy.toy import SCOPE_A, make_context
from tests.unit.prequal.test_criteria import criterion


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "exact",
        "unverified",
        "name_only",
        "no_rows",
        "covered_empty",
        "file_coverage",
        "file_no_coverage",
        "unverified_coverage",
        "stale_coverage",
        "coverage_only",
        "wrong_identifier",
    ],
)
async def test_exact_exclusion_requires_verified_snapshot_row(tmp_path: Path, case: str) -> None:
    rule = criterion(
        CriterionTemplate.exclusion_screen, operator="present", threshold=None, unit="enum"
    )
    criteria = CriteriaSet(
        criteria_set_id=rule.criteria_set_id,
        package_id="SYN-PACKAGE",
        version=1,
        policy_profile_id="prequal_default_us",
        policy_profile_hash="sha256:fixture",
        jurisdiction_profile_id="test",
        work_states=("VA",),
        package_value_usd=None,
        naics_code=None,
        trade_scope=TradeScope(work_states=["VA"]),
        criteria=(rule,),
        source_document_hashes={},
        restricted_templates={},
        frozen_at=None,
        hash=None,
        created_by_result_id="SYN-CRITERIA",
    )
    digest = criteria_set_hash(criteria)
    uei = "SYN123456789"
    raw = {
        "snapshot_id": "SYN-SNAPSHOT",
        "record_ref": "SYN-ROW",
        "content_hash": "sha256:fixture",
        "uei": "OTHER1234567" if case == "name_only" else uei,
        "legal_name": "Synthetic Supply",
        "exclusion_status": "active",
        "effective_on": "2026-01-01",
        "valid_until": "2026-12-31",
    }
    harness = make_context(
        {
            "criteria_set_id": criteria.criteria_set_id,
            "criteria_set_hash": digest,
            "as_of_date": "2026-11-28",
            "registry_checks": {"enabled": ["sam_exclusions"], "mode": "snapshot"},
            "vendors": [
                {
                    "company_id": "SYN-COMPANY",
                    "identifiers": {"uei": uei},
                    "legal_name": "Synthetic Supply" if case == "name_only" else None,
                }
            ],
        }
    )
    coverage = {
        "snapshot_id": "SYN-SNAPSHOT",
        "registry_source_id": "sam_exclusions",
        "content_hash": "sha256:coverage-fixture",
        "uei": "OTHER1234567" if case == "wrong_identifier" else uei,
        "query_basis": "identifier",
        "coverage_note": "Synthetic exclusion snapshot coverage for the requested identifier.",
        "effective_on": "2026-01-01",
        "valid_until": "2026-10-31" if case == "stale_coverage" else "2026-12-31",
    }
    if case != "coverage_only":
        coverage["outcome"] = "no_match"
    manifest = {"sha256:fixture": raw} if case != "unverified" else {}
    if case != "unverified_coverage":
        manifest[coverage["content_hash"]] = coverage
    if case in {
        "covered_empty",
        "unverified_coverage",
        "stale_coverage",
        "coverage_only",
        "wrong_identifier",
    }:
        records = [coverage]
    else:
        records = [] if case == "no_rows" else [raw]
    gateway = Mock(
        sources=Mock(return_value=["sam_exclusions"]), query=AsyncMock(return_value=records)
    )
    verifier = Verifier(None, manifest=manifest)
    registries = gateway
    if case in {"file_coverage", "file_no_coverage"}:
        payload = json.dumps([coverage] if case == "file_coverage" else []).encode()
        path = tmp_path / "sam-exclusions.json"
        path.write_bytes(payload)
        capture = SnapshotManifest(
            source_id="sam_exclusions",
            snapshot_id="SYN-SNAPSHOT",
            as_of=date(2026, 11, 28),
            content_hash="sha256:" + sha256(payload).hexdigest(),
        )
        provider = SamExclusionSnapshot.load(path, capture, as_of=date(2026, 11, 28))
        registries = Registries({capture.source_id: provider})
        verifier = Verifier(None, manifest=provider.verifier_manifest())
        assert await provider.query({"snapshot_id": "SYN-OTHER", "uei": uei}) == []
        assert await provider.query({"snapshot_id": "SYN-SNAPSHOT", "uei": "OTHER1234567"}) == []
        path.write_bytes(payload + b" ")
        with pytest.raises(ValueError, match="hash"):
            SamExclusionSnapshot.load(path, capture, as_of=date(2026, 11, 28))
    llm = Mock()
    store = await open_store(sqlite_url(tmp_path / "exclusion.db"))
    try:
        guard = ScopeGuard.for_run({SCOPE_A}, harness.ctx.access)
        repo = PrequalRepo(store, guard, tables=metadata.tables)
        now = datetime(2026, 11, 28, tzinfo=UTC)
        await repo.save_criteria_set(criteria, scope_id=SCOPE_A, created_at=now)
        await repo.freeze_criteria_set(criteria.criteria_set_id, digest, scope_id=SCOPE_A, at=now)
        ctx = replace(
            harness.ctx,
            specialist_id="vendor_prequalification",
            tool="prequal.assess_vendors",
            llm=llm,
            registries=registries,
            verifier=verifier,
            scope_ids=frozenset({SCOPE_A}),
            store=StoreHandle(store, guard, SCOPE_A),
            request=harness.ctx.request.model_copy(
                update={
                    "snapshot_id": "SYN-SNAPSHOT",
                    "package_id": criteria.package_id,
                    "document_ids": [],
                }
            ),
        )
        outcome = await PrequalSpecialist().run(ctx.tool, ctx.request, ctx)
        if case == "exact":
            assert outcome.status == "needs_human", outcome.errors
            by_type = {item.type: item.payload for item in outcome.findings}
            assert by_type["registry_exclusion_hit"]["uei"] == uei
            assert by_type["criterion_result"]["criterion_status"] == "not_met"
            assert outcome.evidence
            assert all(item.verified for item in outcome.evidence)
        elif case in {"covered_empty", "file_coverage"}:
            by_type = {item.type: item.payload for item in outcome.findings}
            assert "criterion_result" in by_type, (outcome.status, outcome.errors)
            assert by_type["criterion_result"]["criterion_status"] == "met"
            assert by_type["registry_not_found"]["coverage_note"] == coverage["coverage_note"]
            assert by_type["registry_not_found"]["query_basis"] == "identifier"
            assert by_type["criterion_result"]["expires_on"] == "2026-12-31"
            assert outcome.evidence
            assert all(item.verified for item in outcome.evidence)
            if case == "covered_empty":
                gateway.query.assert_awaited_once()
                _, assessment = assessment_repo(ctx)
                saved = assessment.load_vendor_facts(
                    outcome.run.run_id, "SYN-COMPANY", StoredExpiryFacts, scope_id=SCOPE_A
                )
                (rechecked,) = recheck_saved_evaluations(saved.evaluations, date(2025, 12, 31))
                assert rechecked.status == "not_assessed"
                assert rechecked.not_assessed_reason == "out_of_scope"
        elif case == "name_only":
            by_type = {item.type: item.payload for item in outcome.findings}
            assert by_type["criterion_result"]["criterion_status"] == "flagged"
            assert by_type["registry_possible_match"]["identifier_agreement"] is False
            assert "registry_exclusion_hit" not in by_type
            assert any(
                item.reason_code == "POSSIBLE_MATCH" and not item.blocking
                for item in outcome.open_items
            )
            assert all(item.verified for item in outcome.evidence)
        else:
            assert not outcome.findings
            assert not outcome.evidence
        llm.chat.assert_not_called()
    finally:
        await store.stop()
        store.close()
