"""`eval/freeze_hashes.py`: sha256 of each frozen prompt directory, rule pack and
`config/lead_time/pool_method.yaml` for the pre-registration file (DOC4 C14, B11)."""

from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path

import pytest

from amber.eval import freeze_hashes as fh


def _tree(root: Path) -> Path:
    prompts = root / "src" / "amber" / "specialists" / "lead_time" / "prompts"
    (prompts / "v1").mkdir(parents=True)
    (prompts / "v1" / "lt_core.v1.md").write_bytes(b"core prompt\n")
    (prompts / "lt_lead.v1.md").write_bytes(b"lead prompt\n")
    cfg = root / "config"
    (cfg / "rulepacks").mkdir(parents=True)
    (cfg / "rulepacks" / "lead_time.yaml").write_bytes(b"version: 1\n")
    (cfg / "lead_time").mkdir()
    (cfg / "lead_time" / "pool_method.yaml").write_bytes(b"method: pooled\n")
    return root


def _inputs(root: Path) -> fh.Roots:
    return fh.Roots(specialists=root / "src" / "amber" / "specialists", config=root / "config")


def test_hashes_each_input_of_a_specialist_and_the_pool_method(tmp_path: Path) -> None:
    roots = _inputs(_tree(tmp_path))
    rows = fh.freeze_hashes(["lead_time"], roots)
    assert [(r.kind, r.path) for r in rows] == [
        ("prompts", "src/amber/specialists/lead_time/prompts"),
        ("rulepack", "config/rulepacks/lead_time.yaml"),
        ("pool_method", "config/lead_time/pool_method.yaml"),
    ]
    rulepack = rows[1]
    assert rulepack.sha256 == hashlib.sha256(b"version: 1\n").hexdigest()


def test_a_directory_hash_covers_names_and_bytes_and_ignores_bytecode(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    roots = _inputs(root)
    first = fh.freeze_hashes(["lead_time"], roots)[0].sha256
    prompts = roots.specialists / "lead_time" / "prompts"
    (prompts / "__pycache__").mkdir()
    (prompts / "__pycache__" / "x.cpython-312.pyc").write_bytes(b"\x00bytecode")
    assert fh.freeze_hashes(["lead_time"], roots)[0].sha256 == first

    (prompts / "v1" / "lt_core.v1.md").write_bytes(b"core prompt!\n")
    edited = fh.freeze_hashes(["lead_time"], roots)[0].sha256
    assert edited != first

    (prompts / "v1" / "lt_core.v1.md").write_bytes(b"core prompt\n")
    (prompts / "v1" / "lt_core.v1.md").rename(prompts / "v1" / "lt_core2.v1.md")
    assert fh.freeze_hashes(["lead_time"], roots)[0].sha256 not in (first, edited)


def test_output_is_deterministic_across_file_creation_order(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    for root, order in ((a, ["x.md", "y.md", "z.md"]), (b, ["z.md", "x.md", "y.md"])):
        _tree(root)
        prompts = root / "src" / "amber" / "specialists" / "lead_time" / "prompts"
        for name in order:
            (prompts / name).write_bytes(name.encode())
    assert fh.freeze_hashes(["lead_time"], _inputs(a)) == fh.freeze_hashes(
        ["lead_time"], _inputs(b)
    )


@pytest.mark.parametrize(
    "remove",
    [
        "src/amber/specialists/lead_time/prompts",
        "config/rulepacks/lead_time.yaml",
        "config/lead_time/pool_method.yaml",
    ],
)
def test_a_missing_input_is_an_error_never_skipped(tmp_path: Path, remove: str) -> None:
    root = _tree(tmp_path)
    target = root / remove
    if target.is_dir():
        for p in sorted(target.rglob("*"), reverse=True):
            p.rmdir() if p.is_dir() else p.unlink()
        target.rmdir()
    else:
        target.unlink()
    with pytest.raises(fh.FreezeInputMissing, match=remove):
        fh.freeze_hashes(["lead_time"], _inputs(root))


def test_an_empty_prompt_directory_is_missing(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    prompts = root / "src" / "amber" / "specialists" / "lead_time" / "prompts"
    for p in sorted(prompts.rglob("*"), reverse=True):
        p.rmdir() if p.is_dir() else p.unlink()
    (prompts / "__pycache__").mkdir()
    with pytest.raises(fh.FreezeInputMissing, match="no files"):
        fh.freeze_hashes(["lead_time"], _inputs(root))


def test_a_symlink_inside_a_prompt_directory_is_refused(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    prompts = root / "src" / "amber" / "specialists" / "lead_time" / "prompts"
    os.symlink(root / "config" / "rulepacks" / "lead_time.yaml", prompts / "linked.md")
    with pytest.raises(fh.FreezeInputMissing, match="symlink"):
        fh.freeze_hashes(["lead_time"], _inputs(root))


def test_an_unknown_specialist_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown specialist"):
        fh.freeze_hashes(["no_such"], _inputs(_tree(tmp_path)))


def test_the_default_set_is_every_specialist(tmp_path: Path) -> None:
    # nothing but lead_time exists in the tree, so the default (all) run fails on the first gap
    with pytest.raises(fh.FreezeInputMissing):
        fh.freeze_hashes(None, _inputs(_tree(tmp_path)))
    assert "lead_time" in fh.SPECIALIST_FOLDERS
    assert len(fh.SPECIALIST_FOLDERS) == len(set(fh.SPECIALIST_FOLDERS))


def test_main_prints_one_line_per_input_and_exits_nonzero_on_a_gap(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    roots = _inputs(root)
    out, err = io.StringIO(), io.StringIO()
    assert fh.main(["--specialist", "lead_time"], roots=roots, stdout=out, stderr=err) == 0
    lines = out.getvalue().splitlines()
    assert len(lines) == 3
    assert lines[1] == (
        f"{hashlib.sha256(b'version: 1' + bytes([10])).hexdigest()}  rulepack  "
        "config/rulepacks/lead_time.yaml"
    )
    (root / "config" / "lead_time" / "pool_method.yaml").unlink()
    out, err = io.StringIO(), io.StringIO()
    assert fh.main(["--specialist", "lead_time"], roots=roots, stdout=out, stderr=err) == 2
    assert out.getvalue() == ""  # nothing partial is printed
    assert "pool_method.yaml" in err.getvalue()
