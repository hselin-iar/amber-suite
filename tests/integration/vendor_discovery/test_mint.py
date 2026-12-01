from datetime import UTC, datetime
from pathlib import Path

import pytest

from amber.core.contract.tasks.vendor_discovery import IdentityStatus
from amber.core.store import CompanyRepo, open_store, sqlite_url
from amber.core.store.repos.company_write import CompanyWriter
from amber.specialists.vendor_discovery.mint import CompanyMinter, MintPlan, plan_mint


@pytest.mark.asyncio
async def test_collision_extends(tmp_path: Path) -> None:
    key = ("SOS", "us_va", "SYN-SOS")
    identity = IdentityStatus.REGISTRY_MATCHED
    initial = plan_mint(
        identity,
        [key],
        unresolved_match=False,
        lookup=lambda _: None,
        resolve_id=lambda cid: [cid],
        exists=lambda _: False,
    )
    assert isinstance(initial, MintPlan)
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        at = datetime(2026, 12, 1, tzinfo=UTC)
        writer = CompanyWriter(store)
        await writer.mint(
            company_id=initial.company_id, legal_name="Synthetic incumbent", created_at=at
        )
        minter = CompanyMinter(store)
        result = await minter.mint_or_reuse(
            identity,
            [key],
            unresolved_match=False,
            legal_name="Synthetic registrant",
            source_id="SYN-REGISTRY",
            observed_at=at,
        )
        assert isinstance(result, MintPlan)
        assert result.company_id.startswith(initial.company_id)
        assert len(result.company_id.removeprefix("CMP-")) == 16
        assert result.collision_check is not None
        assert result.collision_check.check_id == "VD-MINT-COLLISION"
        repo = CompanyRepo(store)
        assert repo.by_identifier(*key) == result.company_id
        incumbent = repo.get(initial.company_id)
        assert incumbent is not None
        assert incumbent.legal_name == "Synthetic incumbent"
        retry = await minter.mint_or_reuse(
            identity,
            [key],
            unresolved_match=False,
            legal_name="Synthetic registrant",
            source_id="SYN-REGISTRY",
            observed_at=at,
        )
        assert retry == MintPlan(result.company_id, False, ())
    finally:
        await store.stop()
        store.close()
