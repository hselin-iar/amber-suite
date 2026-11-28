"""Schema snapshot gate (DOC3-overall §3.13, change process step 4).

Fails when the change set touches `src/amber/core/contract/`, `schemas/` or `ui/src/contract/` and
the pull request does not carry the `contract-change` label.

The change set is the committed diff `BASE...HEAD` plus staged, unstaged and untracked files, so a
local `make gates` catches an uncommitted edit too.

Environment:
  CONTRACT_GUARD_BASE  git ref to diff against (default: origin/main, else main)
  PR_LABELS            comma-separated labels on the pull request (CI sets it; empty locally)

Run: `python -m tests.gates.contract_guard`
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterable, Sequence

PROTECTED = ("src/amber/core/contract/", "schemas/", "ui/src/contract/")
LABEL = "contract-change"
DEFAULT_BASES = ("origin/main", "main")


def protected_paths(paths: Iterable[str]) -> list[str]:
    return sorted({p for p in paths if any(p.startswith(prefix) for prefix in PROTECTED)})


def violations(paths: Iterable[str], labels: Iterable[str]) -> list[str]:
    if LABEL in {label.strip() for label in labels}:
        return []
    return protected_paths(paths)


def _git(*args: str) -> str | None:
    result = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    return result.stdout if result.returncode == 0 else None


def _lines(output: str | None) -> list[str]:
    return [line for line in (output or "").splitlines() if line]


def resolve_base(explicit: str | None) -> str | None:
    for ref in (explicit,) if explicit else DEFAULT_BASES:
        if _git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}") is not None:
            return ref
    return None


def changed_paths(base: str | None) -> list[str]:
    paths: list[str] = []
    if base is not None:
        committed = _git("diff", "--name-only", f"{base}...HEAD")
        if committed is None:
            raise SystemExit(f"contract guard: cannot diff against {base!r}")
        paths += _lines(committed)
    paths += _lines(_git("diff", "--name-only", "HEAD"))
    paths += _lines(_git("ls-files", "--others", "--exclude-standard"))
    return paths


def main(argv: Sequence[str] | None = None) -> int:
    del argv
    explicit = os.environ.get("CONTRACT_GUARD_BASE") or None
    base = resolve_base(explicit)
    if explicit and base is None:
        print(f"contract guard: base ref {explicit!r} not found", file=sys.stderr)
        return 2
    labels = os.environ.get("PR_LABELS", "").split(",")
    bad = violations(changed_paths(base), labels)
    if bad:
        print(
            f"contract guard: FAIL - {len(bad)} change(s) to locked contract paths without the "
            f"'{LABEL}' label (DOC3-overall §3.13):",
            file=sys.stderr,
        )
        for path in bad:
            print(f"  {path}", file=sys.stderr)
        return 1
    print(f"contract guard: ok (base={base or 'none'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
