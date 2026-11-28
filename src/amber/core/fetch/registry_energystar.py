from collections.abc import Iterable, Mapping
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class RegistryRecordView(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    record_id: str
    brand: str
    model_number: str
    fields: dict[str, object]
    content_hash: str
    retrieved_at: datetime


def query_snapshot(
    records: Iterable[RegistryRecordView],
    query: Mapping[str, str],
) -> list[RegistryRecordView]:
    if set(query) - {"brand", "model_number"}:
        return []
    return [
        row
        for row in records
        if all(getattr(row, key).casefold() == value.casefold() for key, value in query.items())
    ][:10]
