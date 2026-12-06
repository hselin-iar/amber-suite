"""SAM evidence through the production wiring, coordinator and assessment HTTP route."""

import json
import os
from collections.abc import Mapping
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path

import httpx
import pytest

from amber.core.contract.envelope import Envelope
from amber.core.contract.tasks.prequal import CriterionTemplate, TradeScope
from amber.core.coordinator import Coordinator
from amber.core.events import StoreEventLog
from amber.core.store import (
    ScopeGuard,
    SnapshotRecord,
    SnapshotRepo,
    open_store,
    schema,
    sqlite_url,
)
from amber.core.wiring import ProductionRunWiring, ProfileView
from amber.servers.auth import ApiKeys, Principal
from amber.servers.http_app import create_app
from amber.specialists.prequal.models import CriteriaSet
from amber.specialists.prequal.repo import PrequalRepo, criteria_set_hash
from tests.fakes import FakeClock
from tests.integration.toy.toy import profile
from tests.unit.prequal.test_criteria import criterion

_NOW = datetime(2026, 12, 5, 12, tzinfo=UTC)
_SCOPE = "SYN-SAM-SCOPE"
_SNAPSHOT = "SYN-SAM-SNAPSHOT"
_UEI = "SYN123456789"


class _PipelineProfileWiring(ProductionRunWiring):
    def profile(self, profile_id: str) -> ProfileView:
        assert profile_id == "cloud"
        return profile().model_copy(update={"flags": {"eval_mode": "pipeline"}})


def _write_json(path: Path, data: object) -> str:
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    return "sha256:" + sha256(raw).hexdigest()


async def _assess(
    db: Path,
    root: Path,
    snapshot_id: str,
    manifest: Mapping[str, object],
    uei: str,
    as_of: date,
) -> Envelope:
    rule = criterion(
        CriterionTemplate.exclusion_screen, operator="present", threshold=None, unit="enum"
    )
    criteria = CriteriaSet(
        criteria_set_id=rule.criteria_set_id,
        package_id="SYN-SAM-PACKAGE",
        version=1,
        policy_profile_id="prequal_default_us",
        policy_profile_hash="sha256:fixture",
        jurisdiction_profile_id="us_federal_default",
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
    store = await open_store(sqlite_url(db))
    try:
        await store.write(
            lambda conn: conn.execute(
                schema.scope.insert().values(scope_id=_SCOPE, project_id=_SCOPE)
            )
        )
        await SnapshotRepo(store).add(SnapshotRecord(snapshot_id, _NOW, manifest))
        repo = PrequalRepo(
            store, ScopeGuard(frozenset({_SCOPE}), False), tables=schema.metadata.tables
        )
        await repo.save_criteria_set(criteria, scope_id=_SCOPE, created_at=_NOW)
        await repo.freeze_criteria_set(criteria.criteria_set_id, digest, scope_id=_SCOPE, at=_NOW)

        wiring = _PipelineProfileWiring(
            store=store, data_dir=db.parent / "data", snapshots_dir=root, clock=FakeClock(_NOW)
        )
        coordinator = Coordinator(wiring, log=StoreEventLog(store), active_profile="cloud")
        keys = ApiKeys.from_plain({"test-key": Principal(caller="console", roles=("caller",))})
        app = create_app(coordinator, keys)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/v1/vendor_prequalification/assess_vendors",
                headers={"Authorization": "Bearer test-key"},
                json={
                    "schema_version": "1.0.0",
                    "request_id": "REQ-SYN-SAM",
                    "correlation_id": "COR-SYN-SAM",
                    "caller": "console",
                    "project_id": _SCOPE,
                    "package_id": criteria.package_id,
                    "document_ids": [],
                    "jurisdiction_profile_id": "us_federal_default",
                    "deployment_profile_id": "cloud",
                    "mode": "OFFLINE_SNAPSHOT",
                    "snapshot_id": snapshot_id,
                    "task": {
                        "criteria_set_id": criteria.criteria_set_id,
                        "criteria_set_hash": digest,
                        "as_of_date": as_of.isoformat(),
                        "registry_checks": {"enabled": ["sam_exclusions"], "mode": "snapshot"},
                        "vendors": [
                            {
                                "company_id": "SYN-SAM-COMPANY",
                                "identifiers": {"uei": uei},
                            }
                        ],
                    },
                },
            )
        assert response.status_code == 200, response.text
        return Envelope.model_validate(response.json())
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    [
        "exact",
        "absent",
        "wrong_hash",
        "missing_metadata",
        "expired",
        "assessed_before_capture",
        "wrong_verifier",
    ],
)
async def test_production_sam_exclusion(tmp_path: Path, scenario: str) -> None:
    row = {
        "snapshot_id": _SNAPSHOT,
        "record_ref": "SYN-SAM-ROW",
        "content_hash": "sha256:sample",
        "uei": _UEI,
        "exclusion_status": "active",
        "effective_on": "2026-11-01",
        "valid_until": "2026-12-05",
        "legal_name": None,
    }
    manifest = {
        "source_id": "sam_exclusions",
        "snapshot_id": _SNAPSHOT,
        "as_of": "2026-12-05",
        "records_path": "capture.json",
        "content_hash": _write_json(tmp_path / "capture.json", [row]),
        "verifier_manifest_path": "verifier.json",
        "verifier_manifest_hash": _write_json(tmp_path / "verifier.json", {"sha256:sample": row}),
    }
    if scenario == "wrong_hash":
        manifest["content_hash"] = "sha256:" + "0" * 64
    if scenario == "missing_metadata":
        del manifest["as_of"]
    if scenario == "wrong_verifier":
        manifest["verifier_manifest_hash"] = _write_json(
            tmp_path / "verifier.json", {"sha256:sample": {**row, "uei": "SYN123456788"}}
        )
    as_of = {
        "expired": date(2026, 12, 6),
        "assessed_before_capture": date(2026, 12, 4),
    }.get(scenario, _NOW.date())
    result = await _assess(
        tmp_path / "amber.db",
        tmp_path,
        _SNAPSHOT,
        manifest,
        "SYN123456788" if scenario == "absent" else _UEI,
        as_of,
    )
    assert not result.errors, result.errors
    findings = {item.type: item for item in result.findings}
    assert "registry_not_found" not in findings
    if scenario == "exact":
        assert findings["registry_exclusion_hit"].payload["record_ref"] == row["record_ref"]
        assert findings["criterion_result"].payload["criterion_status"] == "not_met"
        assert result.evidence
        assert all(item.verified for item in result.evidence)
    else:
        assert "registry_exclusion_hit" not in findings
        assert not result.evidence
        assert not any(
            item.type == "criterion_result" and item.payload["criterion_status"] == "met"
            for item in result.findings
        )


@pytest.mark.asyncio
async def test_real_sam_capture_through_http(tmp_path: Path) -> None:
    supplied = os.environ.get("AMBER_TEST_SAM_CAPTURE")
    if supplied is None:
        pytest.skip("Set AMBER_TEST_SAM_CAPTURE to a registered public capture directory")
    folder = Path(supplied).resolve()
    metadata = json.loads((folder / "capture-provenance.json").read_bytes())
    manifest = json.loads((folder / "snapshot-manifest.json").read_bytes())
    manifest.update(
        records_path="capture.json",
        verifier_manifest_path="verifier-manifest.json",
        verifier_manifest_hash="sha256:" + metadata["artifacts"]["verifier-manifest.json"],
    )
    rows = json.loads((folder / "capture.json").read_bytes())
    as_of = date.fromisoformat(manifest["as_of"])
    row = next(row for row in rows if row["valid_until"] == as_of.isoformat())
    result = await _assess(
        tmp_path / "real.db", folder, manifest["snapshot_id"], manifest, row["uei"], as_of
    )
    assert not result.errors, result.errors
    assert any(
        f.type == "registry_exclusion_hit" and f.payload["record_ref"] == row["record_ref"]
        for f in result.findings
    )
    assert result.evidence
    assert all(item.verified for item in result.evidence)
