from __future__ import annotations

from pathlib import Path

import pytest

from amber.generator import names
from amber.generator.names import (
    DEFAULT_SNAPSHOTS,
    company_name,
    make_name,
    model_number,
    normalise,
    person_name,
    product_name,
    screen,
)


@pytest.mark.parametrize("kind", ["company", "product", "person", "model_number"])
def test_names_are_deterministic_and_prefixed(kind: names.NameKind) -> None:
    a = make_name(kind, 3, "vendor", snapshot_paths=[])
    assert a == make_name(kind, 3, "vendor", snapshot_paths=[])
    assert a.startswith("SYN-")
    assert a != make_name(kind, 4, "vendor", snapshot_paths=[])


def test_helpers_use_default_snapshots() -> None:
    assert all(p.is_file() for p in DEFAULT_SNAPSHOTS)
    for draw in (company_name, product_name, person_name, model_number):
        n = draw(11, "x")
        assert n.startswith("SYN-")
        assert screen([n]) == [n]


def test_normalise() -> None:
    assert normalise("SYN-Acme  Co., Ltd") == normalise("acme-co ltd") == "acmecoltd"
    assert normalise("syn-Acme") == "acme"


def _snapshot(tmp_path: Path, column: str, rows: list[str]) -> Path:
    path = tmp_path / f"{column}.csv"
    path.write_text(
        "record_number," + column + "\n" + "".join(f"R{i},{r}\n" for i, r in enumerate(rows))
    )
    return path


@pytest.mark.parametrize("column", ["name", "legal_name", "company_name", "entity_name"])
def test_screen_rejects_registry_collisions(tmp_path: Path, column: str) -> None:
    snap = _snapshot(tmp_path, column, ["Synthetic Electrical Company"])
    kept = screen(["SYN-Synthetic electrical-company", "SYN-Other Works"], [snap])
    assert kept == ["SYN-Other Works"]


def test_screen_ignores_other_columns(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path, "postal_code", ["Other Works"])
    assert screen(["SYN-Other Works"], [snap]) == ["SYN-Other Works"]


def test_colliding_name_is_redrawn_deterministically(tmp_path: Path) -> None:
    first = company_name(21, "bidder", snapshot_paths=[])
    snap = _snapshot(tmp_path, "legal_name", [first.removeprefix("SYN-").upper()])
    redrawn = company_name(21, "bidder", snapshot_paths=[snap])
    assert redrawn != first
    assert redrawn.startswith("SYN-")
    assert screen([redrawn], [snap]) == [redrawn]
    assert redrawn == company_name(21, "bidder", snapshot_paths=[snap])


def test_missing_snapshot_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        screen(["SYN-A"], [tmp_path / "absent.csv"])
