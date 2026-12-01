from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path

import pytest

from amber.generator import __main__ as cli
from amber.generator import families
from amber.generator.case import write_case
from tests.unit.generator._toy import FAMILY, TinyParams


@pytest.fixture
def registered() -> Iterator[None]:
    families.register_family(FAMILY)
    yield
    families.unregister_family(FAMILY.name)


def _tree_hashes(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_same_seed_gives_byte_identical_case_directory(tmp_path: Path) -> None:
    a = write_case(FAMILY.generate(5, TinyParams()), tmp_path / "a")
    b = write_case(FAMILY.generate(5, TinyParams()), tmp_path / "b")
    ha, hb = _tree_hashes(a), _tree_hashes(b)
    assert set(ha) == {"case.json", "request.json", "key.json", "documents/bid.pdf"}
    assert ha == hb


def test_different_seed_gives_different_case(tmp_path: Path) -> None:
    a = _tree_hashes(write_case(FAMILY.generate(5, TinyParams()), tmp_path / "a"))
    b = _tree_hashes(write_case(FAMILY.generate(6, TinyParams()), tmp_path / "b"))
    assert a["documents/bid.pdf"] != b["documents/bid.pdf"]
    assert a["key.json"] != b["key.json"]


def test_registry(registered: None) -> None:
    assert families.get_family("tiny_test") is FAMILY
    assert FAMILY in families.all_families()
    families.register_family(FAMILY)  # idempotent for the same object
    with pytest.raises(KeyError, match="nope"):
        families.get_family("nope")


def test_registry_refuses_a_different_family_under_the_same_name(registered: None) -> None:
    from tests.unit.generator._toy import TinyFamily

    with pytest.raises(ValueError, match="tiny_test"):
        families.register_family(TinyFamily())


def test_load_families_imports_family_modules() -> None:
    families.load_families()  # no error with whatever family packages exist


@pytest.mark.parametrize(
    ("text", "seeds"),
    [("0-3", [0, 1, 2, 3]), ("7", [7]), ("1,3,5", [1, 3, 5]), ("0-1,4", [0, 1, 4])],
)
def test_parse_seeds(text: str, seeds: list[int]) -> None:
    assert cli.parse_seeds(text) == seeds


@pytest.mark.parametrize("text", ["", "3-1", "a", "-1", "1,,2"])
def test_parse_seeds_rejects(text: str) -> None:
    with pytest.raises(ValueError, match="seed"):
        cli.parse_seeds(text)


def test_cli_writes_cases(registered: None, tmp_path: Path) -> None:
    rc = cli.main(
        ["--family", "tiny_test", "--split", "dev", "--seeds", "0-1", "--out", str(tmp_path)]
    )
    assert rc == 0
    assert sorted(p.name for p in (tmp_path / "dev").iterdir()) == [
        "tiny_test-0000",
        "tiny_test-0001",
    ]


def test_cli_all_writes_every_registered_family(registered: None, tmp_path: Path) -> None:
    rc = cli.main(["--family", "all", "--split", "ood", "--seeds", "2", "--out", str(tmp_path)])
    assert rc == 0
    assert (tmp_path / "ood" / "tiny_test-0002" / "key.json").is_file()


def test_cli_refuses_sealed_without_flag(
    registered: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = cli.main(
        ["--family", "tiny_test", "--split", "sealed", "--seeds", "0", "--out", str(tmp_path)]
    )
    assert rc != 0
    assert "sealed" in capsys.readouterr().err
    assert not any(tmp_path.iterdir())


def test_cli_sealed_with_flag(registered: None, tmp_path: Path) -> None:
    argv = ["--family", "tiny_test", "--split", "sealed", "--seeds", "0", "--out", str(tmp_path)]
    assert cli.main([*argv, "--sealed-ok"]) == 0
    assert (tmp_path / "sealed" / "tiny_test-0000").is_dir()


def test_cli_unknown_family_exits_non_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = cli.main(["--family", "no_such", "--split", "dev", "--seeds", "0", "--out", str(tmp_path)])
    assert rc != 0
    assert "no_such" in capsys.readouterr().err


def test_cli_bad_seeds_exit_non_zero(registered: None, tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(
            ["--family", "tiny_test", "--split", "dev", "--seeds", "5-1", "--out", str(tmp_path)]
        )
    assert exc.value.code != 0
