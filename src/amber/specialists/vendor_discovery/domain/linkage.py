"""Generate and score blocked record pairs with fixed Splink settings."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import cast

import duckdb
from splink import DuckDBAPI, Linker  # pyright: ignore[reportMissingTypeStubs]


@dataclass(frozen=True)
class LinkageRow:
    record_ref: str
    identifier: str | None
    domain: str | None
    phone: str | None
    name_postal: str | None


def block_keys(row: LinkageRow) -> frozenset[str]:
    return frozenset(
        f"{name}:{value.casefold()}"
        for name, value in (
            ("identifier", row.identifier),
            ("domain", row.domain),
            ("phone", row.phone),
            ("name_postal", row.name_postal),
        )
        if value
    )


def score_blocked(
    left: Sequence[LinkageRow],
    right: Sequence[LinkageRow] | None,
    settings: Mapping[str, object],
) -> tuple[tuple[str, str, Decimal], ...]:
    if not left or (right is not None and not right):
        return ()
    datasets = {"left_records": left}
    if right is not None:
        datasets["right_records"] = right
    with duckdb.connect(":memory:") as connection:
        for table, records in datasets.items():
            connection.execute(
                f"CREATE TABLE {table} (unique_id VARCHAR, identifier VARCHAR, domain VARCHAR, "
                "phone VARCHAR, name_postal VARCHAR)"
            )
            connection.executemany(
                f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?)",
                [(r.record_ref, r.identifier, r.domain, r.phone, r.name_postal) for r in records],
            )
        link_type = "dedupe_only" if right is None else "link_only"
        linker = Linker(
            list(datasets),
            {**settings, "link_type": link_type},
            db_api=DuckDBAPI(connection),
            set_up_basic_logging=False,
        )
        model = linker.inference.predict(threshold_match_probability=0.0)
        scores = cast(list[dict[str, object]], model.as_record_dict())
    return tuple(
        sorted(
            (
                str(row["unique_id_l"]),
                str(row["unique_id_r"]),
                Decimal(str(row["match_probability"])),
            )
            for row in scores
        )
    )
