"""Keep one verified representative per original source citation."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from amber.core.contract.tasks.lead_time import EvidenceRowRecord, Rank

_RANK: dict[Rank, int] = {"R1": 0, "R2": 1, "M": 2, "R3": 2, "R4": 3, "X": 3, "Q": 4, "D": 5}


@dataclass(frozen=True)
class DedupeResult:
    kept: tuple[EvidenceRowRecord, ...]
    dropped: tuple[tuple[str, Literal["duplicate_of_original"]], ...]
    groups: Mapping[str, tuple[str, ...]]


def collapse_reposts(
    rows: Sequence[EvidenceRowRecord],
    registry_originals: frozenset[str],
) -> DedupeResult:
    by_original: dict[str, list[EvidenceRowRecord]] = defaultdict(list)
    for row in rows:
        by_original[row.original_source_key].append(row)
    kept: list[EvidenceRowRecord] = []
    dropped: list[tuple[str, Literal["duplicate_of_original"]]] = []
    groups: dict[str, tuple[str, ...]] = {}
    for key, group in sorted(by_original.items()):
        groups[key] = tuple(sorted(row.row_id for row in group))
        verified = [row for row in group if row.verified]
        primary = [row for row in verified if row.source_id in registry_originals]
        representative = min(
            primary or verified or group,
            key=lambda row: (_RANK[row.rank], row.publish_date or date.max, row.row_id),
        )
        if len(group) > 1:
            publication = min(
                (row.publish_date for row in group if row.publish_date is not None),
                default=None,
            )
            rank = representative.rank
            if not primary and _RANK[rank] < _RANK["R4"] and rank != "R3":
                rank = "R3"
            representative = representative.model_copy(
                update={"rank": rank, "publish_date": publication}
            )
        kept.append(representative)
        dropped.extend(
            (row_id, "duplicate_of_original")
            for row_id in groups[key]
            if row_id != representative.row_id
        )
    return DedupeResult(tuple(kept), tuple(dropped), groups)
