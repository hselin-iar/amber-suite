"""weights_manifest: the checker's weights hash (deterministic, content and name sensitive)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from amber.deployment.local.weights_manifest import main, tree_manifest, tree_sha256


def populate(root: Path, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


FILES = {"config.json": b"{}", "sub/b.bin": b"bbb", "a.txt": b"aaa", "sub/deep/c": b"c"}


def test_manifest_lines_are_sorted_posix_paths_with_file_hashes(tmp_path: Path) -> None:
    populate(tmp_path, FILES)
    lines = tree_manifest(tmp_path).splitlines()
    assert [ln.split("  ", 1)[1] for ln in lines] == [
        "a.txt",
        "config.json",
        "sub/b.bin",
        "sub/deep/c",
    ]
    assert lines[0] == f"{hashlib.sha256(b'aaa').hexdigest()}  a.txt"
    manifest = tree_manifest(tmp_path)
    assert tree_sha256(tmp_path) == hashlib.sha256(manifest.encode()).hexdigest()


def test_hash_is_independent_of_creation_order_and_location(tmp_path: Path) -> None:
    one, two = tmp_path / "one", tmp_path / "two"
    populate(one, FILES)
    populate(two, dict(reversed(list(FILES.items()))))
    assert tree_sha256(one) == tree_sha256(two)


def test_a_changed_byte_or_name_changes_the_hash(tmp_path: Path) -> None:
    base, byte, name = tmp_path / "base", tmp_path / "byte", tmp_path / "name"
    populate(base, FILES)
    populate(byte, {**FILES, "a.txt": b"aab"})
    populate(name, {("renamed.txt" if k == "a.txt" else k): v for k, v in FILES.items()})
    assert len({tree_sha256(base), tree_sha256(byte), tree_sha256(name)}) == 3


def test_an_extra_or_missing_file_changes_the_hash(tmp_path: Path) -> None:
    base, extra = tmp_path / "base", tmp_path / "extra"
    populate(base, FILES)
    populate(extra, {**FILES, "new": b""})
    assert tree_sha256(base) != tree_sha256(extra)


def test_symlinks_are_followed_like_the_hf_cache_layout(tmp_path: Path) -> None:
    cache = tmp_path / "models--x--y"
    populate(cache, {"blobs/abc": b"weights", "blobs/def": b"{}"})
    snap = cache / "snapshots" / "rev"
    snap.mkdir(parents=True)
    os.symlink("../../blobs/abc", snap / "pytorch_model.bin")
    os.symlink("../../blobs/def", snap / "config.json")
    flat = tmp_path / "flat"
    populate(flat, {"pytorch_model.bin": b"weights", "config.json": b"{}"})
    assert tree_manifest(snap) == tree_manifest(flat)
    (cache / "blobs" / "abc").write_bytes(b"weighTs")
    assert tree_sha256(snap) != tree_sha256(flat)


def test_empty_directory_has_the_hash_of_the_empty_manifest(tmp_path: Path) -> None:
    assert tree_manifest(tmp_path) == ""
    assert tree_sha256(tmp_path) == hashlib.sha256(b"").hexdigest()


def test_a_missing_root_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(NotADirectoryError):
        tree_sha256(tmp_path / "nope")


def test_cli_prints_the_hash_and_writes_the_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, out = tmp_path / "root", tmp_path / "WEIGHTS.manifest"
    populate(root, FILES)
    assert main([str(root), "--write-manifest", str(out)]) == 0
    assert capsys.readouterr().out == tree_sha256(root) + "\n"
    assert out.read_text() == tree_manifest(root)
    assert main([str(tmp_path / "nope")]) == 2
