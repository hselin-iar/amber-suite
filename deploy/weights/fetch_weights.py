"""Pinned GGUF download for `make private-build` (DOC3-private_deployment §P.3.10).

Connected host only. Never run on the demo laptop and never writes weights inside the repository.

    fetch_weights.py fetch --candidates FILE --candidate ID --amber-home DIR --env-file FILE
        Reads one entry `{id, repo, file, revision, licence, sha256?}` from the `candidates:` list
        of FILE (default config/deployment/smoke_candidates.yaml, DOC3 §P.1), refuses placeholder
        values and any revision that is not a 40-hex commit id (a branch or tag can move),
        downloads exactly that file at that revision with huggingface_hub into
        DIR/weights/<file>, hashes it (and refuses a hash different from a pinned `sha256`), then
        sets MODEL_FILE, MODEL_SHA256, MODEL_REPO and MODEL_REVISION in the env file (other lines
        kept).
    fetch_weights.py verify --file PATH --sha256 HEX
        Hashes PATH and compares it with HEX (macOS dev mode runs this before the native
        llama-server starts).

Exit: 0 done / hash equal; 1 refused (placeholder, moving revision, hash mismatch, target inside
the repository); 2 could not run (missing input, unreadable file, huggingface_hub unavailable,
download error).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CANDIDATES = REPO_ROOT / "config" / "deployment" / "smoke_candidates.yaml"
COMMIT = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
REPO_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")
PLAIN_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
CHUNK = 1 << 20

Downloader = Callable[[str, str, str, Path], Path]
"""(repo, file, revision, into_dir) -> path of the downloaded file."""


class Refused(Exception):
    """A pinned-input rule failed (exit 1)."""


class CannotRun(Exception):
    """An input or tool is unavailable (exit 2)."""


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            while chunk := fh.read(CHUNK):
                digest.update(chunk)
    except OSError as exc:
        raise CannotRun(f"cannot read {path} ({type(exc).__name__})") from exc
    return digest.hexdigest()


def normalise_sha(raw: str) -> str:
    value = raw.strip().lower().removeprefix("sha256:")
    if not HEX64.match(value):
        raise CannotRun("sha256 must be 64 hex characters (optional sha256: prefix)")
    return value


def is_placeholder(value: object) -> bool:
    text = str(value).strip().lower()
    return not text or text == "tbd" or text.startswith("<") or "no_public_default" in text


def load_candidate(path: Path, candidate_id: str) -> Mapping[str, Any]:
    import yaml

    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CannotRun(f"candidates file {path} does not exist") from exc
    except (OSError, yaml.YAMLError) as exc:
        raise CannotRun(f"cannot read candidates file {path} ({type(exc).__name__})") from exc
    rows: Any = cast("dict[str, Any]", raw).get("candidates") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        raise CannotRun(f"{path} has no `candidates:` list")
    matches = [
        cast("dict[str, Any]", r)
        for r in cast("list[Any]", rows)
        if isinstance(r, dict) and cast("dict[str, Any]", r).get("id") == candidate_id
    ]
    if len(matches) != 1:
        raise CannotRun(f"{path} has {len(matches)} entries with id {candidate_id!r} (need 1)")
    return matches[0]


def check_pins(entry: Mapping[str, Any]) -> tuple[str, str, str, str | None]:
    """(repo, file, revision, pinned sha256 or None); raises Refused on any unpinned value."""
    for key in ("repo", "file", "revision", "licence"):
        if key not in entry or is_placeholder(entry[key]):
            raise Refused(f"candidate field {key!r} is missing or a placeholder")
    basis = entry.get("basis")
    if basis is not None and is_placeholder(basis):
        raise Refused("candidate basis is a placeholder")
    repo, file, revision = str(entry["repo"]), str(entry["file"]), str(entry["revision"])
    if not COMMIT.match(revision):
        raise Refused(f"revision {revision!r} is not a 40-hex commit id (a branch or tag can move)")
    if not REPO_ID.match(repo):
        raise Refused(f"repo {repo!r} is not <owner>/<name>")
    if not PLAIN_FILE.match(file):
        raise Refused(f"file {file!r} is not a plain file name")
    pinned = entry.get("sha256")
    if pinned is None:
        return repo, file, revision, None
    if is_placeholder(pinned):
        raise Refused("candidate sha256 is a placeholder")
    try:
        return repo, file, revision, normalise_sha(str(pinned))
    except CannotRun as exc:
        raise Refused(f"candidate sha256: {exc}") from exc


def weights_dir(amber_home: str) -> Path:
    home = Path(amber_home)
    if not home.is_absolute():
        raise CannotRun("--amber-home must be an absolute path")
    target = (home / "weights").resolve()
    if target == REPO_ROOT or REPO_ROOT in target.parents:
        raise Refused(f"weights directory {target} is inside the repository")
    return target


def hf_download(repo: str, file: str, revision: str, into: Path) -> Path:
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    try:
        from huggingface_hub import hf_hub_download  # pyright: ignore[reportMissingImports]
    except ImportError as exc:
        raise CannotRun(
            "huggingface_hub is not importable; make private-build runs this with "
            "`uv run --with huggingface_hub` on the connected host"
        ) from exc
    download = cast("Callable[..., str]", hf_hub_download)
    return Path(download(repo_id=repo, filename=file, revision=revision, local_dir=str(into)))


def set_env_keys(env_file: Path, values: Mapping[str, str]) -> None:
    """Replace (or append) `KEY=value` lines for `values`; every other line is kept as is."""
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
        mode = env_file.stat().st_mode & 0o777
    except FileNotFoundError:
        lines, mode = [], 0o600
    pattern = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=")
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        m = pattern.match(line)
        if m and m.group(1) in values:
            if m.group(1) not in seen:
                out.append(f"{m.group(1)}={values[m.group(1)]}")
                seen.add(m.group(1))
            continue
        out.append(line)
    out.extend(f"{k}={v}" for k, v in values.items() if k not in seen)
    fd, tmp = tempfile.mkstemp(dir=env_file.parent, prefix=f".{env_file.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out) + "\n")
        os.chmod(tmp, mode)
        os.replace(tmp, env_file)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def fetch(args: argparse.Namespace, download: Downloader) -> None:
    repo, file, revision, pinned = check_pins(load_candidate(Path(args.candidates), args.candidate))
    target_dir = weights_dir(args.amber_home)
    env_file = Path(args.env_file)
    if not env_file.parent.is_dir():
        raise CannotRun(f"directory of {env_file} does not exist")
    target_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target_dir, prefix=".fetch-") as tmp:
        try:
            got = download(repo, file, revision, Path(tmp))
        except (CannotRun, Refused):
            raise
        except Exception as exc:
            raise CannotRun(f"download failed ({type(exc).__name__}: {exc})") from exc
        actual = sha256_of(got)
        if pinned is not None and actual != pinned:
            raise Refused(f"sha256 of {file} is {actual}, the candidate pins {pinned}")
        if got.is_symlink():
            staged = Path(tmp) / f".staged-{file}"
            shutil.copyfile(got, staged)
            os.replace(staged, target_dir / file)
        else:
            os.replace(got, target_dir / file)
    keys = {"MODEL_FILE": file, "MODEL_SHA256": actual, "MODEL_REPO": repo}
    set_env_keys(env_file, {**keys, "MODEL_REVISION": revision})
    print(f"fetch_weights: {repo}@{revision} {file} sha256 {actual} -> {target_dir / file}")


def verify(args: argparse.Namespace) -> int:
    expected = normalise_sha(args.sha256)
    actual = sha256_of(Path(args.file))
    if actual != expected:
        print(f"fetch_weights: sha256 mismatch: expected {expected}, got {actual}", file=sys.stderr)
        return 1
    print(f"fetch_weights: sha256 matches ({actual})")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="fetch_weights.py", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--candidates", default=str(DEFAULT_CANDIDATES))
    f.add_argument("--candidate", required=True)
    f.add_argument("--amber-home", required=True)
    f.add_argument("--env-file", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--file", required=True)
    v.add_argument("--sha256", required=True)
    return p


def main(argv: Sequence[str] | None = None, download: Downloader = hf_download) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    try:
        if args.command == "verify":
            return verify(args)
        fetch(args, download)
    except Refused as exc:
        print(f"fetch_weights: refused: {exc}", file=sys.stderr)
        return 1
    except CannotRun as exc:
        print(f"fetch_weights: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
