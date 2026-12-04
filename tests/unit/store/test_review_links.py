"""`ReviewLinkRepo` (A10 row 12): the coordinator's single writer for `ReviewLink.state` and
`Finding.dispute_state`. Links move open -> superseded / cleared_by_rerun / resolved_by_human
(the staleness path: a re-run of the producer clears its open challenges); every read and write
is checked against the run's scopes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import insert, select

from amber.core.contract.envelope import Access
from amber.core.coordinator.reviewer_trigger import (
    RoundInfo,
    apply_review_effects,
    clear_by_rerun,
    resolve_by_human,
)
from amber.core.store import ResultRepo, ScopeGuard, ScopeViolation, Store
from amber.core.store import schema as t
from amber.core.store.repos.review_links import ReviewLinkRepo
from amber.core.store.schema_reviewer import reviewer_review_link as link
from tests.unit.store.conftest import make_envelope, make_evidence, make_finding

OWNER = "S-OWNER"
OTHER = "S-OTHER"
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def _guard(*scopes: str) -> ScopeGuard:
    return ScopeGuard.for_run(set(scopes), Access(roles=["operator"], price_view=False))


async def _plant(store: Store) -> str:
    ev = make_evidence("Delivery 14 weeks ARO", document_id="DOC-2")
    f = make_finding("test.delivery", "line-1", [ev], payload={"weeks": 14})
    await ResultRepo(store).save(_guard(OWNER), OWNER, make_envelope([f], [ev]))
    return f.finding_id


async def _link(
    store: Store, rid: str, target: str, *, round_no: int = 1, scope: str = OWNER
) -> None:
    row: dict[str, Any] = {
        "review_finding_id": rid,
        "target_finding_id": target,
        "scope_id": scope,
        "result_id": "R-RV",
        "target_subject_key": "SK-1",
        "target_output_hash": "h1",
        "check_kind": "source_support",
        "verdict": "not_supported",
        "rubric_version": "rc-rubric-0.3",
        "heterogeneity": "different_family",
        "round_no": round_no,
        "correlation_id": f"COR-{round_no}",
        "state": "open",
        "cache_key": f"ck-{rid}",
        "created_at": NOW,
    }
    await store.write(lambda conn: conn.execute(insert(link).values(**row)))


def _states(store: Store) -> dict[str, str]:
    with store.read() as conn:
        return dict(conn.execute(select(link.c.review_finding_id, link.c.state)).all())  # type: ignore[arg-type]


def _dispute(store: Store, fid: str) -> str:
    with store.read() as conn:
        q = select(t.finding.c.dispute_state).where(t.finding.c.finding_id == fid)
        return str(conn.execute(q).scalar_one())


@pytest.mark.asyncio
async def test_round_two_supersedes_round_one_and_disputes_the_target(store: Store) -> None:
    target = await _plant(store)
    await _link(store, "RF-1", target)
    await _link(store, "RF-2", target, round_no=2)
    repo = ReviewLinkRepo(store, _guard(OWNER))
    assert repo.open_links(target) == [("RF-1", 1), ("RF-2", 2)]
    env = make_envelope([], []).model_copy(
        update={
            "findings": [
                make_finding("test.delivery", "line-1", []).model_copy(
                    update={
                        "finding_id": "RF-2",
                        "type": "cross_specialist_inconsistency",
                        "severity": "blocking",
                        "target_finding_ids": [target],
                    }
                )
            ]
        }
    )
    fx = await apply_review_effects(env, repo, round_info=RoundInfo(2, "COR-1"))
    assert _states(store) == {"RF-1": "superseded", "RF-2": "open"}
    assert _dispute(store, target) == "disputed"
    assert fx.escalated == [target]
    assert fx.follow_up_allowed is False


@pytest.mark.asyncio
async def test_a_rerun_clears_open_links_and_resolves_the_dispute(store: Store) -> None:
    target = await _plant(store)
    await _link(store, "RF-1", target)
    repo = ReviewLinkRepo(store, _guard(OWNER))
    await repo.set_dispute_state(target, "disputed")
    assert await clear_by_rerun(repo, target, check_kinds={"source_support"}) == ["RF-1"]
    assert _states(store) == {"RF-1": "cleared_by_rerun"}
    assert _dispute(store, target) == "resolved"
    assert repo.open_links(target) == []


@pytest.mark.asyncio
async def test_human_resolution(store: Store) -> None:
    target = await _plant(store)
    await _link(store, "RF-1", target)
    repo = ReviewLinkRepo(store, _guard(OWNER))
    await resolve_by_human(repo, target, review_finding_id="RF-1")
    assert _states(store) == {"RF-1": "resolved_by_human"}
    assert _dispute(store, target) == "resolved"


@pytest.mark.asyncio
async def test_another_scope_can_neither_read_nor_write_links(store: Store) -> None:
    target = await _plant(store)
    await _link(store, "RF-1", target)
    outsider = ReviewLinkRepo(store, _guard(OTHER))
    with pytest.raises(ScopeViolation):
        outsider.open_links(target)
    with pytest.raises(ScopeViolation):
        await outsider.set_link_state("RF-1", target, "superseded")
    with pytest.raises(KeyError):
        await ReviewLinkRepo(store, _guard(OWNER)).set_link_state("RF-X", target, "superseded")
    assert _states(store) == {"RF-1": "open"}


def _disputing(rid: str, target: str) -> Any:
    return make_envelope([], []).model_copy(
        update={
            "findings": [
                make_finding("test.delivery", "line-1", []).model_copy(
                    update={
                        "finding_id": rid,
                        "type": "cross_specialist_inconsistency",
                        "severity": "review",
                        "target_finding_ids": [target],
                    }
                )
            ]
        }
    )


@pytest.mark.asyncio
async def test_a_closed_link_never_moves_again(store: Store) -> None:
    """superseded -> resolved_by_human is a no-op, and the dispute is not resolved by it."""
    target = await _plant(store)
    await _link(store, "RF-1", target)
    repo = ReviewLinkRepo(store, _guard(OWNER))
    await repo.set_dispute_state(target, "disputed")
    assert await repo.set_link_state("RF-1", target, "superseded") is True
    assert await resolve_by_human(repo, target, review_finding_id="RF-1") is False
    assert await repo.set_link_state("RF-1", target, "cleared_by_rerun") is False
    assert _states(store) == {"RF-1": "superseded"}
    assert _dispute(store, target) == "disputed"


@pytest.mark.asyncio
async def test_a_link_never_moves_back_to_open(store: Store) -> None:
    target = await _plant(store)
    await _link(store, "RF-1", target)
    repo = ReviewLinkRepo(store, _guard(OWNER))
    with pytest.raises(ValueError, match="only moves out of 'open'"):
        await repo.set_link_state("RF-1", target, "open")
    await repo.set_link_state("RF-1", target, "resolved_by_human")
    with pytest.raises(ValueError, match="only moves out of 'open'"):
        await repo.set_link_state("RF-1", target, "open")
    assert _states(store) == {"RF-1": "resolved_by_human"}


@pytest.mark.asyncio
async def test_resolve_then_supersede_keeps_the_human_resolution(store: Store) -> None:
    """A later round superseding a link a person already resolved writes nothing."""
    target = await _plant(store)
    await _link(store, "RF-1", target)
    await _link(store, "RF-2", target, round_no=2)
    repo = ReviewLinkRepo(store, _guard(OWNER))
    assert await resolve_by_human(repo, target, review_finding_id="RF-1") is True
    assert await repo.set_link_state("RF-1", target, "superseded") is False
    fx = await apply_review_effects(_disputing("RF-2", target), repo, round_info=RoundInfo(2))
    assert fx.superseded_links == []
    assert _states(store) == {"RF-1": "resolved_by_human", "RF-2": "open"}


@pytest.mark.asyncio
async def test_a_settled_review_finding_never_reopens_the_dispute(store: Store) -> None:
    """The same review finding applied again (a replay) leaves a resolved dispute resolved."""
    target = await _plant(store)
    await _link(store, "RF-1", target)
    repo = ReviewLinkRepo(store, _guard(OWNER))
    fx = await apply_review_effects(_disputing("RF-1", target), repo)
    assert fx.disputed == [target]
    assert _dispute(store, target) == "disputed"
    assert await resolve_by_human(repo, target, review_finding_id="RF-1") is True
    assert _dispute(store, target) == "resolved"
    again = await apply_review_effects(_disputing("RF-1", target), repo)
    assert again.disputed == []
    assert _dispute(store, target) == "resolved"


@pytest.mark.asyncio
async def test_dispute_if_open_checks_and_writes_in_one_transaction(store: Store) -> None:
    """10d: the link-state check and the dispute write are one `store.write`."""
    target = await _plant(store)
    await _link(store, "RF-1", target)
    repo = ReviewLinkRepo(store, _guard(OWNER))
    writes = 0
    real = store.write

    async def counting(op: Any) -> Any:
        nonlocal writes
        writes += 1
        return await real(op)

    store.write = counting  # type: ignore[method-assign]
    assert await repo.dispute_if_open("RF-1", target) is True
    assert writes == 1
    assert _dispute(store, target) == "disputed"
    await repo.set_link_state("RF-1", target, "resolved_by_human")
    await repo.set_dispute_state(target, "resolved")
    assert await repo.dispute_if_open("RF-1", target) is False
    assert _dispute(store, target) == "resolved"
    # a review finding with no stored link (code-lane flag) still disputes
    assert await repo.dispute_if_open("RF-NEW", target) is True


@pytest.mark.asyncio
async def test_links_lists_every_state_and_is_scope_checked(store: Store) -> None:
    target = await _plant(store)
    await _link(store, "RF-1", target)
    await _link(store, "RF-2", target, round_no=2)
    repo = ReviewLinkRepo(store, _guard(OWNER))
    await repo.set_link_state("RF-1", target, "superseded")
    rows = repo.links(target)
    assert [(r.review_finding_id, r.round_no, r.state, r.correlation_id) for r in rows] == [
        ("RF-1", 1, "superseded", "COR-1"),
        ("RF-2", 2, "open", "COR-2"),
    ]
    assert rows[0].target_output_hash == "h1"
    with pytest.raises(ScopeViolation):
        ReviewLinkRepo(store, _guard(OTHER)).links(target)


@pytest.mark.asyncio
async def test_settle_is_all_or_nothing(store: Store) -> None:
    """S1: the link move and the dispute write are one transaction; when the dispute write
    fails (target unknown) the link stays open, so a later settle can still land."""
    await _link(store, "RF-1", "F-MISSING")
    repo = ReviewLinkRepo(store, _guard(OWNER))
    with pytest.raises(KeyError):
        await resolve_by_human(repo, "F-MISSING", review_finding_id="RF-1")
    assert _states(store) == {"RF-1": "open"}
