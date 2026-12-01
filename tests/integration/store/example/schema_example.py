"""A dummy specialist schema module (SP2 proof): the pattern every `schema_<x>.py` follows.

Tables are defined on the shared `metadata` with the specialist's prefix, carry `scope_id`,
and ship with exactly one Alembic revision whose down_revision is the current head.
"""

from __future__ import annotations

from sqlalchemy import Column, Integer, String, Table, Text

from amber.core.store.schema import metadata

example_note = Table(
    "example_note",
    metadata,
    Column("note_id", Integer, primary_key=True, autoincrement=True),
    Column("scope_id", String, nullable=False),
    Column("result_id", String, nullable=False),
    Column("body", Text, nullable=False),
)
