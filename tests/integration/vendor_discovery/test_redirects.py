from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from amber.core.contract import Access, HumanDecision
from amber.core.store import CompanyRepo, DecisionRepo, ScopeGuard, open_store, sqlite_url
from amber.core.store.repos.company_write import CompanyWriter
from amber.core.store.schema import metadata
from amber.core.verifier import Verifier
from amber.core.wiring import StoreHandle
from amber.specialists.vendor_discovery.redirects import (
    apply_identity_decisions,
    resolve_excluded_companies,
)
from amber.specialists.vendor_discovery.repo import VdRepo
from amber.specialists.vendor_discovery.specialist import VendorDiscoverySpecialist
from tests.integration.toy.toy import SCOPE_A, SCOPE_B, make_context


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


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["merge", "split", "other_scope"])
async def test_redirect_recheck_uses_scoped_decision(tmp_path: Path, case: str) -> None:
    store = await open_store(sqlite_url(tmp_path / "redirect.db"))
    old, new = "SYN-OLD", "SYN-SURVIVOR"
    allowed = case != "other_scope"
    successors = ["SYN-CHILD", new] if case == "split" else [new]
    harness = make_context({"company_ids": [old], "checks": ["REDIRECT"]})
    llm, registries = Mock(), Mock()
    now = harness.clock.now()
    try:
        decision_scope = SCOPE_A if allowed else SCOPE_B
        guard = ScopeGuard.for_run({SCOPE_A}, harness.ctx.access)
        write = ScopeGuard.for_run({decision_scope}, harness.ctx.access)
        writer = CompanyWriter(store)
        await writer.write_all(
            *(
                writer.mint_op(company_id=ident, legal_name=ident, created_at=now)
                for ident in (old, *successors)
            )
        )
        decision = HumanDecision.model_validate(
            {
                "decision_id": "DEC-SYN-REDIRECT",
                "kind": "identity_confirmation",
                "subject_ref": old,
                "subject_hash": "sha256:synthetic",
                "decided_by": "synthetic-operator",
                "decided_at": now,
                "reasons": [],
                "decision": {
                    "action": "split" if case == "split" else "same",
                    "subject_ids": [old, *successors],
                    "survivor_company_id": None if case == "split" else new,
                    "successor_groups": [["SYN-A"], ["SYN-B"]] if case == "split" else [],
                },
            }
        )
        await DecisionRepo(store).append(write, decision_scope, decision)
        await writer.redirect(
            old_company_id=old,
            new_company_ids=successors,
            kind="split" if case == "split" else "merge",
            decision_id=decision.decision_id,
            at=now,
        )
        ctx = replace(
            harness.ctx,
            specialist_id="vendor_discovery",
            tool="vendor_discovery.recheck_entities",
            scope_ids=frozenset({SCOPE_A}),
            store=StoreHandle(store, guard, SCOPE_A),
            registries=registries,
            llm=llm,
            verifier=Verifier(None),
            request=harness.ctx.request.model_copy(update={"document_ids": []}),
        )
        outcome = await VendorDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
        if allowed:
            assert outcome.status == "complete", outcome.errors
            (finding,) = outcome.findings
            assert finding.type == "vendor_discovery.entity_redirect"
            assert finding.payload["new_company_ids"] == successors
            assert finding.payload["decision_id"] == decision.decision_id
            assert outcome.evidence
            assert all(item.verified for item in outcome.evidence)
        else:
            assert outcome.status == "needs_human"
            assert not outcome.findings
            assert not outcome.evidence
            assert decision.decision_id not in outcome.model_dump_json()
        assert not llm.mock_calls
        assert not registries.mock_calls
    finally:
        await store.stop()
        store.close()
