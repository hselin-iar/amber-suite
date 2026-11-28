"""Row helpers shared by the repositories."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Row

__all__ = ["as_dict"]


def as_dict(row: Row[Any]) -> dict[str, Any]:
    """A result row as a plain dict (SQLAlchemy's public `Row._asdict`)."""
    return row._asdict()  # pyright: ignore[reportPrivateUsage]
