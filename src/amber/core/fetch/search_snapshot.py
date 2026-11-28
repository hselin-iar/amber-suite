import re
import sqlite3
from contextlib import closing


def search_pages(pages, query, source_ids, limit):
    tokens = re.findall(r"\w+", query)
    if not tokens or limit <= 0:
        return []
    scope = None if source_ids is None else set(source_ids)
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE VIRTUAL TABLE pages USING fts5(id UNINDEXED, url UNINDEXED, title, body)")
        db.executemany("INSERT INTO pages VALUES (?, ?, ?, ?)", (
            (page.page_id, page.url, page.title, page.text)
            for page in pages if scope is None or page.source_id in scope
        ))
        return db.execute(
            "SELECT id, title, url FROM pages WHERE pages MATCH ? ORDER BY bm25(pages), url, id LIMIT ?",
            (" OR ".join(f'"{token}"' for token in tokens), limit),
        ).fetchall()
