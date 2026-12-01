from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

from amber.core.contract import Access
from amber.core.store import CompanyRepo, ScopeGuard, open_store, sqlite_url
from amber.core.store.repos.company_write import CompanyWriter
from amber.core.store.schema import metadata
from amber.specialists.vendor_discovery.redirects import apply_identity_decisions, validate_split
from amber.specialists.vendor_discovery.repo import VdRepo


def test_redirect_split_requires_an_exact_partition() -> None:
    assert validate_split({"SOS:1", "UEI:2"}, [["UEI:2"], ["SOS:1"]]) == (("SOS:1",), ("UEI:2",))
    with pytest.raises(ValueError, match="exactly once"):
        validate_split({"SOS:1", "UEI:2"}, [["SOS:1"], ["SOS:1"]])


@pytest.mark.asyncio
async def test_company_writes_and_cursor_commit_or_rollback_together(tmp_path: Path) -> None:
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        scope_id = "SYN-OWNER"
        at = datetime(2026, 11, 29, tzinfo=UTC)
        guard = ScopeGuard.for_run([scope_id], Access(roles=[], price_view=False))
        repo = VdRepo(store, guard, tables=metadata.tables)
        writer = CompanyWriter(store)
        survivor = writer.mint_op(company_id="SYN-SURVIVOR", legal_name="Synthetic", created_at=at)
        missing_target = writer.redirect_op(
            old_company_id="SYN-SURVIVOR",
            new_company_ids=["SYN-MISSING"],
            kind="merge",
            decision_id=None,
            at=at,
        )
        with pytest.raises(IntegrityError):
            await apply_identity_decisions(
                repo, writer, scope_id, 1, survivor, missing_target, at=at
            )
        assert CompanyRepo(store).get("SYN-SURVIVOR") is None
        assert repo.load_cursor(scope_id) == 0
        await apply_identity_decisions(repo, writer, scope_id, 1, survivor, at=at)
        assert CompanyRepo(store).get("SYN-SURVIVOR") is not None
        assert repo.load_cursor(scope_id) == 1
    finally:
        await store.stop()
        store.close()
