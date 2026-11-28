import re
import sqlite3
from collections.abc import Iterable, Sequence
from contextlib import closing
from typing import cast

from .fetch_snapshot import SnapshotPage


def search_pages(
    pages: Iterable[SnapshotPage],
    query: str,
    source_ids: Sequence[str] | None,
    limit: int,
) -> list[tuple[str, str, str]]:
    tokens = re.findall(r"\w+", query)
    if not tokens or limit <= 0:
        return []
    scope = None if source_ids is None else set(source_ids)
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(
            "CREATE VIRTUAL TABLE pages USING fts5(id UNINDEXED, url UNINDEXED, title, body)"
        )
        db.executemany(
            "INSERT INTO pages VALUES (?, ?, ?, ?)",
            (
                (page.page_id, page.url, page.title, page.text)
                for page in pages
                if scope is None or page.source_id in scope
            ),
        )
        rows = db.execute(
            "SELECT id, title, url FROM pages WHERE pages MATCH ? "
            "ORDER BY bm25(pages), url, id LIMIT ?",
            (" OR ".join(f'"{token}"' for token in tokens), limit),
        ).fetchall()
        return cast("list[tuple[str, str, str]]", rows)
