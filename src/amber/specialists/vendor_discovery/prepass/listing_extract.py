"""Locate names in explicitly labelled source tables and text lines."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from amber.core.contract import Locator
from amber.core.ingest import PageData

_NAME_HEADERS = frozenset({"company name", "dealer name", "distributor name", "legal name"})
_NAME_LINE = re.compile(
    r"^(?:company|dealer|distributor|legal)[ \t]+name[ \t]*:[ \t]*(?P<name>[^\r\n]{1,200}?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)


@dataclass(frozen=True)
class ListingRow:
    surface_name: str
    locator: Locator


def labelled_listings(page: PageData) -> tuple[ListingRow, ...]:
    return tuple(
        ListingRow(
            surface_name=match["name"],
            locator=Locator(page=page.page_no, bbox=None, char_span=match.span("name")),
        )
        for match in _NAME_LINE.finditer(page.text)
        if match["name"].strip()
    )


def extract_listings(pages: Sequence[PageData]) -> tuple[ListingRow, ...]:
    rows: list[ListingRow] = []
    for page in pages:
        for table in page.tables:
            columns = [
                i
                for i, cell in enumerate(table.header)
                if " ".join(cell.text.casefold().split()) in _NAME_HEADERS
            ]
            if len(columns) != 1:
                continue
            column = columns[0]
            for index, row in enumerate(table.rows, 1):
                if len(row) != len(table.header):
                    continue
                cell = row[column]
                name = cell.text.strip()
                if not name or cell.data_class is not None:
                    continue
                rows.append(
                    ListingRow(
                        surface_name=name,
                        locator=Locator(
                            page=table.page_no,
                            bbox=cell.bbox,
                            table_id=table.table_id,
                            row=index,
                            col=column + 1,
                        ),
                    )
                )
    return tuple(rows)
