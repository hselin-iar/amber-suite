"""Validate the company partition implied by a human split decision."""

from collections.abc import Collection, Sequence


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
