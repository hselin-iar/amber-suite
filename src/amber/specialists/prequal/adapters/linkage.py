"""Generate offline cross-source candidates. Splink scores do not drive registry decisions."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import duckdb
from splink import DuckDBAPI, Linker  # pyright: ignore[reportMissingTypeStubs]


@dataclass(frozen=True)
class LinkageRow:
    record_ref: str
    uei: str | None
    name_token_prefix: str | None


def candidate_pairs(
    vendors: Sequence[LinkageRow],
    registry: Sequence[LinkageRow],
    settings_path: Path,
) -> tuple[tuple[str, str], ...]:
    if not vendors or not registry:
        return ()
    settings = cast("dict[str, object]", json.loads(settings_path.read_bytes()))
    if settings.get("link_type") != "link_only":
        raise ValueError("Registry candidate generation requires link-only settings")
    with duckdb.connect(":memory:") as connection:
        connection.execute(
            "CREATE TABLE a_vendors (unique_id VARCHAR, uei VARCHAR, name_token_prefix VARCHAR)"
        )
        connection.execute(
            "CREATE TABLE b_registry (unique_id VARCHAR, uei VARCHAR, name_token_prefix VARCHAR)"
        )
        connection.executemany(
            "INSERT INTO a_vendors VALUES (?, ?, ?)",
            [(row.record_ref, row.uei, row.name_token_prefix) for row in vendors],
        )
        connection.executemany(
            "INSERT INTO b_registry VALUES (?, ?, ?)",
            [(row.record_ref, row.uei, row.name_token_prefix) for row in registry],
        )
        linker = Linker(
            ["a_vendors", "b_registry"],
            settings,
            db_api=DuckDBAPI(connection),
            set_up_basic_logging=False,
        )
        predictions = linker.inference.predict(threshold_match_probability=0.0)
        records = cast("list[dict[str, str]]", predictions.as_record_dict())
    return tuple(sorted({(record["unique_id_l"], record["unique_id_r"]) for record in records}))
