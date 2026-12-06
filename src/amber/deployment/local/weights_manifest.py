"""Deterministic hash of a weights directory (PD-14 / PD-19 / RT-05 for the `checker` service).

The manifest has one line `<sha256 hex>  <posix relative path>\\n` for every regular file under
the root (symlinks are followed, so a Hugging Face snapshot dir lists the blobs it points at),
sorted by relative path. The weights hash is the sha256 of that manifest text.

Dependency-free on purpose: `Dockerfile.checker` copies this one file into the build stage and
the runtime image, and the tests import the same code. Command line:

    python weights_manifest.py ROOT                      print the weights hash
    python weights_manifest.py ROOT --write-manifest F   write the manifest to F, print the hash
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

__all__ = ["main", "tree_manifest", "tree_sha256"]

_CHUNK = 1 << 20


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def tree_manifest(root: Path | str) -> str:
    """The manifest text of `root`; raises `NotADirectoryError` when it is not a directory."""
    base = Path(root)
    if not base.is_dir():
        raise NotADirectoryError(str(base))
    files = sorted(
        ((p.relative_to(base).as_posix(), p) for p in base.rglob("*") if p.is_file()),
        key=lambda item: item[0],
    )
    return "".join(f"{_file_sha256(path)}  {rel}\n" for rel, path in files)


def tree_sha256(root: Path | str) -> str:
    """sha256 hex of `tree_manifest(root)`."""
    return hashlib.sha256(tree_manifest(root).encode("utf-8")).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="sha256 of a weights directory manifest")
    parser.add_argument("root", type=Path)
    parser.add_argument("--write-manifest", type=Path, metavar="FILE")
    args = parser.parse_args(argv)
    try:
        manifest = tree_manifest(args.root)
    except OSError as exc:
        sys.stderr.write(f"weights_manifest: {exc}\n")
        return 2
    if args.write_manifest is not None:
        args.write_manifest.write_text(manifest, encoding="utf-8")
    sys.stdout.write(hashlib.sha256(manifest.encode("utf-8")).hexdigest() + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
