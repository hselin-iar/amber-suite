"""Production RunWiring & store adapters (Task 4: StoreBlobStore, StoreDocumentRepoPort,
StoreSnapshotRegistrySource, ProductionRunWiring with deployment_hooks & human API keys)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from amber.core.agent.budget import BudgetHandle, budget_for
from amber.core.contract.envelope import Access, Request
from amber.core.contract.registries import DataClass, RoleAlias
from amber.core.coordinator import Coordinator
from amber.core.events import StoreEventLog, TraceBlobGate
from amber.core.ingest.models import DocumentRecord
from amber.core.llm import ModelUnavailable
from amber.core.store import (
    SnapshotRecord,
    SnapshotRepo,
    StoreBlobStore,
    StoreDocumentRepoPort,
    StoreSnapshotRegistrySource,
    open_store,
    sqlite_url,
)
from amber.core.store import schema as t
from amber.core.store.engine import Store
from amber.core.wiring import ProductionRunWiring
from amber.deployment.hooks import deployment_hooks
from amber.deployment.runtime import DEPLOYMENT_SCOPE, bind_runtime, build_runtime
from amber.servers.auth import ApiKeys
from tests.unit.deployment.dp_helpers import copy_config
from tests.unit.deployment.dp_runtime import CORE_SUBNET, FakeClock

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_store_adapters_blob_doc_and_snapshot_registry(tmp_path: Path) -> None:
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    clock = FakeClock(NOW)
    try:
        # 1) StoreBlobStore + TraceBlobGate
        blobs = StoreBlobStore(store, clock)
        ref_int = blobs.put(b"internal notes", scope_id="SC-1", data_class=DataClass.INTERNAL)
        ref_price = blobs.put(b"125000 USD", scope_id="SC-1", data_class=DataClass.PRICE)
        assert blobs.describe(ref_int.ref) == ("SC-1", "internal")
        assert blobs.get(ref_int.ref) == b"internal notes"

        no_price_gate = TraceBlobGate(
            blobs, Access(roles=["viewer"], price_view=False), frozenset({"SC-1"})
        )
        assert no_price_gate.get(ref_int) == b"internal notes"
        with pytest.raises(PermissionError, match="price_view"):
            no_price_gate.get(ref_price)

        # 2) StoreDocumentRepoPort (after scope row exists for FK)
        await store.write(
            lambda conn: conn.execute(
                t.scope.insert().values(
                    scope_id="SC-1", project_id="PRJ-1", bidder_or_vendor_id=None
                )
            )
        )
        doc_repo = StoreDocumentRepoPort(store)
        raw_bytes = b"syn pdf bytes"
        sha = hashlib.sha256(raw_bytes).hexdigest()
        rec = DocumentRecord(
            document_id="DOC-SYN-1",
            scope_id="SC-1",
            doc_type="spec",
            version="v1",
            document_version_hash=sha,
            path="/originals/ab/c",
            page_count=2,
        )
        doc_repo.add(rec)
        assert doc_repo.get("DOC-SYN-1") == rec
        assert doc_repo.by_hash(sha) == rec
        assert doc_repo.list("SC-1") == [rec]
        with pytest.raises(ValueError, match="already registered"):
            doc_repo.add(
                DocumentRecord(
                    document_id="DOC-SYN-1",
                    scope_id="SC-1",
                    doc_type="bid",
                    version="v2",
                    document_version_hash=sha,
                    path="/other",
                    page_count=3,
                )
            )

        # 3) StoreSnapshotRegistrySource
        snap_dir = tmp_path / "snapshots"
        snap_dir.mkdir()
        (snap_dir / "sam.json").write_text(
            json.dumps(
                [{"uei": "SYN-UEI-1", "active": "true"}, {"uei": "SYN-UEI-2", "active": "false"}]
            ),
            encoding="utf-8",
        )
        await SnapshotRepo(store).add(
            SnapshotRecord(
                snapshot_id="SNAP-1",
                created_at=NOW,
                manifest={"source_id": "sam_exclusions", "records_path": "sam.json"},
            )
        )
        reg = StoreSnapshotRegistrySource(store, source_id="sam_exclusions", snapshots_dir=snap_dir)
        hits = await reg.query({"snapshot_id": "SNAP-1", "uei": "SYN-UEI-1"})
        assert hits == [{"uei": "SYN-UEI-1", "active": "true"}]
    finally:
        await store.stop()
        store.close()


def test_human_api_keys_get_human_role() -> None:
    key = "syn-human-operator-secret"
    digest = hashlib.sha256(key.encode()).hexdigest()
    raw = json.dumps(
        {
            digest: {
                "caller": "amber",
                "roles": ["caller", "viewer", "operator"],
                "price_view": False,
                "human": "nilesh",
            }
        }
    )
    keys = ApiKeys.from_env({"AMBER_API_KEYS": raw})
    principal = keys.authenticate(key)
    assert principal.actor == "human:nilesh"
    assert "human" in principal.roles


@pytest.mark.asyncio
async def test_production_run_wiring_uses_runtime_profile_hooks_and_gateway(tmp_path: Path) -> None:
    import shutil

    from amber.core.wiring import CONFIG_ROOT

    cfg = copy_config(tmp_path)
    shutil.copy2(CONFIG_ROOT / "ingest.yaml", cfg / "ingest.yaml")
    shutil.copy2(CONFIG_ROOT / "models.yaml", cfg / "models.yaml")
    shutil.copytree(CONFIG_ROOT / "jurisdictions", cfg / "jurisdictions")
    shutil.copy2(CONFIG_ROOT / "rulepacks" / "reviewer.yaml", cfg / "rulepacks" / "reviewer.yaml")
    data_dir = tmp_path / "data"
    logs_dir = tmp_path / "logs"
    probe_dir = tmp_path / "probes"
    hf_dir = tmp_path / "hostfacts"
    req_dir = tmp_path / "requests"
    for d in (data_dir, logs_dir, probe_dir, hf_dir, req_dir):
        d.mkdir(parents=True)

    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    clock = FakeClock(NOW)
    rt = build_runtime(
        profile_path=cfg / "profiles" / "private.yaml",
        store=store,
        logs_dir=logs_dir,
        probe_dir=probe_dir,
        hostfacts_dir=hf_dir,
        core_subnet=CORE_SUBNET,
        clock=clock,
    )
    try:
        bind_runtime(rt)
        hooks = deployment_hooks(rt, store=store, requests_dir=req_dir)
        await hooks.refresh_posture()
        wiring = ProductionRunWiring(
            store=store,
            runtime=rt,
            config_dir=cfg,
            data_dir=data_dir,
            clock=clock,
        )
        assert wiring.profile("private") is rt.profile.view

        req = Request(
            schema_version="1.0.0",
            request_id="REQ-PROD-1",
            correlation_id="COR-PROD-1",
            caller="deployment",
            project_id=DEPLOYMENT_SCOPE,
            package_id=None,
            document_ids=[],
            jurisdiction_profile_id="private_us_conservative",
            deployment_profile_id="private",
            task={},
        )
        coord = Coordinator(
            wiring,
            log=StoreEventLog(store),
            active_profile="private",
            hooks=hooks,
        )
        # Run deployment.check_profile through the production wiring + coordinator
        env = await coord.run(
            req,
            access=Access(roles=["caller", "viewer", "operator", "human"], price_view=False),
            specialist="private_deployment",
            tool="deployment.check_profile",
        )
        assert env.run.profile_hash == rt.profile.hash
        # R-DP-1: deployment tools run in pipeline mode, never refused for running agentic.
        assert env.run.mode == "pipeline"
        assert not any("R-DP-1" in e.message for e in env.errors)

        # Gateway built for private pre-SP10 still refuses actual model calls with ModelUnavailable
        class _NoopEvents:
            def emit(self, kind: str, payload: object, /) -> None:
                _ = (kind, payload)

        ctx = wiring.context(
            request=req,
            specialist_id="private_deployment",
            tool="deployment.check_profile",
            size="small",
            mode="pipeline",
            access=Access(roles=["caller", "viewer", "operator", "human"], price_view=False),
            scope_ids=frozenset({DEPLOYMENT_SCOPE}),
            profile=rt.profile.view,
            run_id="RUN-PROBE-1",
            events=_NoopEvents(),
            budget=BudgetHandle(budget_for("small", rt.profile.view.max_budgets), clock=clock),
            follow_up_parent=None,
            depth=0,
        )
        with pytest.raises(ModelUnavailable):
            await ctx.llm.chat(RoleAlias.SMALL, [{"role": "user", "content": "hi"}], ctx=ctx)
        # models.yaml has no capabilities block for llamacpp/minicheck: those aliases stay
        # unavailable instead of running on invented capabilities.
        for alias in (RoleAlias.SMALL, RoleAlias.CHECKER):
            with pytest.raises(ModelUnavailable, match="no model for this alias"):
                ctx.llm.runtime(alias)
    finally:
        bind_runtime(None)
        await rt.close()
        await store.stop()
        store.close()


def _doc(document_id: str, scope_id: str, payload: bytes) -> DocumentRecord:
    return DocumentRecord(
        document_id=document_id,
        scope_id=scope_id,
        doc_type="spec",
        version="v1",
        document_version_hash=hashlib.sha256(payload).hexdigest(),
        path=None,
        page_count=1,
    )


@pytest.mark.asyncio
async def test_blob_get_refuses_content_that_does_not_match_its_sha256(tmp_path: Path) -> None:
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        blobs = StoreBlobStore(store, FakeClock(NOW))
        ref = blobs.put(b"original", scope_id="SC-1", data_class=DataClass.INTERNAL)
        await store.write(lambda conn: None)  # drain the queued blob write
        assert blobs.get(ref.ref) == b"original"
        await store.write(
            lambda conn: conn.execute(
                t.trace_blob.update()
                .where(t.trace_blob.c.ref == ref.ref)
                .values(content=b"tampered")
            )
        )
        with pytest.raises(ValueError, match="sha256"):
            blobs.get(ref.ref)
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_a_failed_queued_document_write_is_not_served_from_memory(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        repo = StoreDocumentRepoPort(store)
        rec = _doc("DOC-SYN-ORPHAN", "SC-NO-ROW", b"orphan")  # no scope row: FK fails
        repo.add(rec)
        await store.write(lambda conn: None)  # the failed write has completed
        with pytest.raises(KeyError):
            repo.get("DOC-SYN-ORPHAN")
        assert repo.by_hash(rec.document_version_hash) is None
        assert repo.list("SC-NO-ROW") == []
        assert "DOC-SYN-ORPHAN" in caplog.text
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_a_failed_synchronous_document_write_raises_and_is_not_served(
    tmp_path: Path,
) -> None:
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    await store.stop()
    try:
        repo = StoreDocumentRepoPort(store)
        rec = _doc("DOC-SYN-ORPHAN", "SC-NO-ROW", b"orphan")
        with pytest.raises(Exception, match="FOREIGN KEY"):
            repo.add(rec)
        with pytest.raises(KeyError):
            repo.get("DOC-SYN-ORPHAN")
    finally:
        store.close()


async def _registry(tmp_path: Path, manifest: dict[str, object]) -> tuple[Store, Path]:
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    snap_dir = tmp_path / "snapshots"
    snap_dir.mkdir()
    await SnapshotRepo(store).add(
        SnapshotRecord(snapshot_id="SNAP-1", created_at=NOW, manifest=manifest)
    )
    return store, snap_dir


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("manifest", "files", "query"),
    [
        (
            {"source_id": "sam_exclusions", "records_path": "sam.json"},
            {},
            {"snapshot_id": "SNAP-1"},
        ),
        (
            {"source_id": "sam_exclusions", "records_path": "sam.txt"},
            {"sam.txt": "uei\nX\n"},
            {"snapshot_id": "SNAP-1"},
        ),
        (
            {"source_id": "sam_exclusions", "records_path": "../outside.json"},
            {},
            {"snapshot_id": "SNAP-1"},
        ),
        ({"source_id": "sam_exclusions"}, {}, {"snapshot_id": "SNAP-1"}),
        (
            {"source_id": "sam_exclusions", "records_path": "sam.json"},
            {"sam.json": "[]"},
            {"snapshot_id": "SNAP-MISSING"},
        ),
        ({"source_id": "sam_exclusions", "records_path": "sam.json"}, {"sam.json": "[]"}, {}),
        (
            {"source_id": "bls_ppi", "records_path": "sam.json"},
            {"sam.json": "[]"},
            {"snapshot_id": "SNAP-1"},
        ),
        ({"records_path": "sam.json"}, {"sam.json": "[]"}, {"snapshot_id": "SNAP-1"}),
        (
            {"source_id": "sam_exclusions", "records_path": "sam.json"},
            {"sam.json": '{"not": "a list"}'},
            {"snapshot_id": "SNAP-1"},
        ),
    ],
    ids=[
        "file-missing",
        "suffix",
        "outside-dir",
        "no-path",
        "snapshot-missing",
        "no-snapshot-id",
        "other-source",
        "no-source-id",
        "not-a-list",
    ],
)
async def test_snapshot_registry_raises_lookup_error_instead_of_empty(
    tmp_path: Path, manifest: dict[str, object], files: dict[str, str], query: dict[str, str]
) -> None:
    store, snap_dir = await _registry(tmp_path, manifest)
    try:
        for name, text in files.items():
            (snap_dir / name).write_text(text, encoding="utf-8")
        reg = StoreSnapshotRegistrySource(store, source_id="sam_exclusions", snapshots_dir=snap_dir)
        with pytest.raises(LookupError):
            await reg.query(query)
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_snapshot_registry_without_a_snapshots_dir_raises(tmp_path: Path) -> None:
    store, _ = await _registry(tmp_path, {"source_id": "sam_exclusions", "records_path": "a.json"})
    try:
        reg = StoreSnapshotRegistrySource(store, source_id="sam_exclusions")
        with pytest.raises(LookupError):
            await reg.query({"snapshot_id": "SNAP-1"})
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_snapshot_registry_empty_matching_rows_is_still_an_empty_list(tmp_path: Path) -> None:
    store, snap_dir = await _registry(
        tmp_path, {"source_id": "sam_exclusions", "records": [{"uei": "SYN-UEI-1"}]}
    )
    try:
        reg = StoreSnapshotRegistrySource(store, source_id="sam_exclusions", snapshots_dir=snap_dir)
        assert await reg.query({"snapshot_id": "SNAP-1", "uei": "SYN-UEI-9"}) == []
        assert await reg.query({"snapshot_id": "SNAP-1"}) == [{"uei": "SYN-UEI-1"}]
    finally:
        await store.stop()
        store.close()
