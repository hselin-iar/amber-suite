"""In-memory indexed lookups over one verified registry snapshot."""

from decimal import Decimal
from types import TracebackType
from typing import Literal

import duckdb

from amber.specialists.prequal.adapters.base import RegistryRow, RegistrySnapshot


def classify_registry_match(
    score: Decimal,
    identifier_agreement: bool,
    name_possible: Decimal,
) -> Literal["exact_identifier", "possible", "none"]:
    if identifier_agreement:
        return "exact_identifier"
    return "possible" if score >= name_possible else "none"


class RegistryIndex:
    def __init__(self, snapshot: RegistrySnapshot) -> None:
        self.snapshot = snapshot
        self._records = {row.record_ref: row for row in snapshot.records}
        self._db = duckdb.connect(":memory:")
        try:
            self._db.execute(
                "CREATE TABLE fields (record_ref VARCHAR, field VARCHAR, value VARCHAR)"
            )
            fields = [
                (row.record_ref, name, value)
                for row in snapshot.records
                for name, value in row.fields.items()
                if value
            ]
            if fields:
                self._db.executemany("INSERT INTO fields VALUES (?, ?, ?)", fields)
            self._db.execute("CREATE INDEX lookup_fields ON fields(field, value)")
        except BaseException:
            self._db.close()
            raise

    def __enter__(self) -> "RegistryIndex":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._db.close()

    def lookup(self, field: str, value: str) -> tuple[RegistryRow, ...]:
        matches = self._db.execute(
            "SELECT record_ref FROM fields WHERE field = ? AND value = ? ORDER BY record_ref",
            [field, value],
        ).fetchall()
        return tuple(self._records[record_ref] for (record_ref,) in matches)
