"""Run the store's Alembic migrations (DOC3-overall §3.5, §3.12 hot spot 2).

The revisions live in `migrations/` (a plain Alembic directory; flow in its README.md).
`upgrade(url)` brings a database to head; `make db-upgrade` runs this module's `main`.
`extra_version_locations` lets a test apply a revision kept outside the package.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

__all__ = [
    "DEFAULT_DB_PATH",
    "MIGRATIONS_DIR",
    "alembic_config",
    "default_url",
    "heads",
    "main",
    "upgrade",
]

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
DEFAULT_DB_PATH = Path("data/amber.db")


def default_url() -> str:
    return os.environ.get("AMBER_DB_URL", f"sqlite:///{DEFAULT_DB_PATH}")


def alembic_config(url: str, extra_version_locations: Sequence[Path] = ()) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    locations = [MIGRATIONS_DIR / "versions", *extra_version_locations]
    cfg.set_main_option("version_locations", " ".join(str(p) for p in locations))
    cfg.set_main_option("path_separator", "space")
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def upgrade(
    url: str, revision: str = "heads", extra_version_locations: Sequence[Path] = ()
) -> None:
    if url.startswith("sqlite:///") and url != "sqlite:///:memory:":
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    command.upgrade(alembic_config(url, extra_version_locations), revision)


def heads(extra_version_locations: Sequence[Path] = ()) -> list[str]:
    script = ScriptDirectory.from_config(alembic_config("sqlite://", extra_version_locations))
    return list(script.get_heads())


def main(argv: list[str]) -> int:
    action = argv[0] if argv else "upgrade"
    if action == "upgrade":
        url = default_url()
        upgrade(url)
        print(f"store upgraded to {', '.join(heads())} at {url}")
        return 0
    if action == "heads":
        print("\n".join(heads()))
        return 0
    print(f"unknown action {action!r} (upgrade | heads)", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
