"""Apply planned company identity writes and validate split partitions."""

from collections.abc import Collection, Sequence
from datetime import datetime

from amber.core.store import CompanyRepo, WriteOp
from amber.core.store.repos.company_write import CompanyWriter
from amber.specialists.vendor_discovery.repo import VdRepo


async def apply_identity_decisions(
    repo: VdRepo,
    writer: CompanyWriter,
    scope_id: str,
    last_seq: int,
    *company_ops: WriteOp[None],
    at: datetime,
) -> None:
    """Commit a batch of planned company changes with its decision cursor."""
    await writer.write_all(*company_ops, repo.advance_cursor_op(scope_id, last_seq, at=at))


def resolve_excluded_companies(
    companies: CompanyRepo, exclude_company_ids: Collection[str]
) -> set[str]:
    """Expand stale exclusions to their live survivors or split successors."""
    return {
        live
        for company_id in set(exclude_company_ids)
        for live in companies.resolve_id(company_id)
        if companies.get(live) is not None
    }


def validate_split(
    current_identifiers: Collection[str],
    successor_groups: Sequence[Sequence[str]],
) -> tuple[tuple[str, ...], ...]:
    groups = tuple(tuple(sorted(group)) for group in successor_groups)
    if len(groups) < 2 or any(not group for group in groups):
        raise ValueError("A split requires at least two nonempty groups")
    assigned = tuple(identifier for group in groups for identifier in group)
    if len(assigned) != len(set(assigned)) or set(assigned) != set(current_identifiers):
        raise ValueError("A split must partition all current identifiers exactly once")
    return tuple(sorted(groups))
