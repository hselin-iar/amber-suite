"""Tabular route hook (CR-DOC3-schedule_risk-01): a registered reader, never parsed by core."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from amber.core.ingest import (
    IngestConfig,
    InMemoryDocumentRepo,
    OriginalStore,
    Provenance,
    VirtualTable,
    document_tables,
    parse_page,
    register_document,
    register_tabular_reader,
    scan_issues,
)
from amber.core.ingest import tabular as tabular_module

RAW = b"ERMHDR\t8.0\n%T\tTASK\n%F\ttask_id\ttask_code\n%R\t1001\tSYN-A100\n"


class FakeScheduleReader:
    def __init__(self) -> None:
        self.paths: list[Path] = []

    def read_tables(self, path: Path) -> Sequence[VirtualTable]:
        self.paths.append(path)
        assert path.read_bytes() == RAW
        return (
            VirtualTable("PROJECT", ("proj_id", "proj_short_name"), (("1", "SYN-P"),)),
            VirtualTable(
                "TASK",
                ("task_id", "task_code", "target_drtn_hr_cnt"),
                (("1001", "SYN-A100", "40.0"), ("1002", "SYN-A200", "0.15")),
            ),
        )


@pytest.fixture
def reader() -> Iterator[FakeScheduleReader]:
    fake = FakeScheduleReader()
    register_tabular_reader("schedule_test", fake)
    yield fake
    tabular_module._READERS.pop("schedule_test")  # pyright: ignore[reportPrivateUsage]


def test_schedule_file_becomes_virtual_tables(
    reader: FakeScheduleReader, tmp_path: Path, config: IngestConfig
) -> None:
    repo, originals = InMemoryDocumentRepo(), OriginalStore(tmp_path)
    record = register_document(
        repo,
        originals,
        scope_id="SCOPE-1",
        data=RAW,
        doc_type="schedule_test",
        provenance=Provenance(origin="synthetic"),
    )
    path = originals.path(record.document_version_hash)
    assert originals.read(record.document_version_hash) == RAW
    assert record.page_count == 2

    page = parse_page(record, path, 2, config)
    assert (page.route, page.page_no, page.tokens) == ("tabular", 2, ())
    (table,) = page.tables
    assert (table.table_id, table.page_no) == ("TASK", 2)
    assert [c.text for c in table.header] == ["task_id", "task_code", "target_drtn_hr_cnt"]
    assert table.rows[1][2].text == "0.15"
    assert table.rows[1][2].bbox is None

    assert [t.table_id for t in document_tables(record, path, config)] == ["PROJECT", "TASK"]
    assert scan_issues(record, path, config) == ()
    assert reader.paths
    assert all(p == path for p in reader.paths)


def test_missing_table_index_raises(
    reader: FakeScheduleReader, tmp_path: Path, config: IngestConfig
) -> None:
    repo, originals = InMemoryDocumentRepo(), OriginalStore(tmp_path)
    record = register_document(
        repo,
        originals,
        scope_id="SCOPE-1",
        data=RAW,
        doc_type="schedule_test",
        provenance=Provenance(origin="synthetic"),
    )
    with pytest.raises(IndexError):
        parse_page(record, originals.path(record.document_version_hash), 3, config)
    del reader
