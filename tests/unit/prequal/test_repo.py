from datetime import UTC, datetime
from pathlib import Path

import pytest

from amber.core.contract import Access
from amber.core.store import ScopeGuard, ScopeViolation, open_store, sqlite_url
from amber.core.store.schema import metadata
from amber.core.store.schema_prequal import TABLES
from amber.specialists.prequal.domain.criteria_hash import criteria_set_hash
from amber.specialists.prequal.models import CriteriaSet
from amber.specialists.prequal.repo import PolicyBlocked, PrequalRepo


@pytest.mark.asyncio
async def test_repo_criteria_freeze_retry_and_scope(tmp_path: Path) -> None:
    at = datetime(2026, 11, 29, tzinfo=UTC)
    draft = CriteriaSet.model_validate(
        {
            "criteria_set_id": "SYN-SET",
            "package_id": "SYN-PACKAGE",
            "version": 1,
            "policy_profile_id": "synthetic",
            "policy_profile_hash": "sha256:synthetic",
            "jurisdiction_profile_id": "synthetic",
            "work_states": ["VA"],
            "package_value_usd": None,
            "naics_code": None,
            "trade_scope": {"work_states": ["VA"]},
            "criteria": [],
            "source_document_hashes": {},
            "restricted_templates": {},
            "frozen_at": None,
            "hash": None,
            "created_by_result_id": "SYN-RESULT",
        }
    )
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        await store.write(lambda conn: metadata.create_all(conn, tables=list(TABLES)))
        repo = PrequalRepo(
            store,
            ScopeGuard.for_run(["SYN-OWNER"], Access(roles=[], price_view=False)),
            tables=metadata.tables,
        )
        await repo.save_criteria_set(draft, scope_id="SYN-OWNER", created_at=at)
        with pytest.raises(PolicyBlocked):
            repo.get_frozen_criteria_set("SYN-SET", scope_id="SYN-OWNER")
        digest = criteria_set_hash(draft)
        await repo.freeze_criteria_set("SYN-SET", digest, scope_id="SYN-OWNER", at=at)
        await repo.freeze_criteria_set("SYN-SET", digest, scope_id="SYN-OWNER", at=at)
        await repo.mark_first_vendor_read("SYN-SET", at, scope_id="SYN-OWNER")
        assert (
            repo.get_frozen_criteria_set("SYN-SET", scope_id="SYN-OWNER").first_vendor_read_at == at
        )
        with pytest.raises(ScopeViolation):
            repo.latest_frozen_for_package("SYN-PACKAGE", scope_id="SYN-OTHER")
        with pytest.raises(PolicyBlocked):
            await repo.save_criteria_set(
                draft.model_copy(update={"policy_profile_id": "other"}),
                scope_id="SYN-OWNER",
                created_at=at,
            )
    finally:
        await store.stop()
        store.close()
