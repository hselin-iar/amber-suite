from datetime import UTC, datetime
from pathlib import Path

import pytest

from amber.core.contract import Access
from amber.core.store import CompanyRepo, ScopeGuard, open_store, sqlite_url
from amber.core.store.repos.company_write import CompanyWriter
from amber.core.store.schema import metadata
from amber.specialists.vendor_discovery.redirects import (
    apply_identity_decisions,
    resolve_excluded_companies,
)
from amber.specialists.vendor_discovery.repo import VdRepo


@pytest.mark.asyncio
async def test_merge_split_exclude(tmp_path: Path) -> None:
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        scope_id = "SYN-OWNER"
        at = datetime(2026, 12, 1, tzinfo=UTC)
        guard = ScopeGuard.for_run([scope_id], Access(roles=[], price_view=False))
        repo = VdRepo(store, guard, tables=metadata.tables)
        companies = CompanyRepo(store)
        writer = CompanyWriter(store)
        old, survivor, first, second = ("SYN-OLD", "SYN-SURVIVOR", "SYN-FIRST", "SYN-SECOND")
        await writer.write_all(
            *(
                writer.mint_op(company_id=cid, legal_name=cid, created_at=at)
                for cid in (old, survivor, first, second)
            )
        )
        merge = writer.redirect_op(
            old_company_id=old, new_company_ids=[survivor], kind="merge", decision_id=None, at=at
        )
        await apply_identity_decisions(repo, writer, scope_id, 1, merge, at=at)
        assert resolve_excluded_companies(companies, [old]) == {survivor}
        split = writer.redirect_op(
            old_company_id=survivor,
            new_company_ids=[first, second],
            kind="split",
            decision_id=None,
            at=at,
        )
        await apply_identity_decisions(repo, writer, scope_id, 2, split, at=at)
        assert resolve_excluded_companies(companies, [old, "SYN-UNKNOWN"]) == {first, second}
        assert companies.get(old) is not None
        assert companies.get(survivor) is not None
        assert repo.load_cursor(scope_id) == 2
    finally:
        await store.stop()
        store.close()
