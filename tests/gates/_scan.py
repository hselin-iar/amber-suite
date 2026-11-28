"""Shared helpers for the CI gate tests: repo paths and AST import scanning."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
AMBER_ROOT = SRC_ROOT / "amber"


@dataclass(frozen=True)
class ImportHit:
    path: Path
    line: int
    module: str


def iter_python_files(*roots: Path) -> Iterator[Path]:
    for root in roots:
        if root.is_file():
            yield root
            continue
        for path in sorted(root.rglob("*.py")):
            if ".venv" in path.parts or "__pycache__" in path.parts:
                continue
            yield path


def imported_modules(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """Yield (line, dotted module) for every import, including dynamic string imports."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.lineno, node.module
            for alias in node.names:
                yield node.lineno, f"{node.module}.{alias.name}"
        elif isinstance(node, ast.Call) and _is_dynamic_import(node.func):
            first = node.args[0] if node.args else None
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                yield node.lineno, first.value


def _is_dynamic_import(func: ast.expr) -> bool:
    if isinstance(func, ast.Name):
        return func.id in {"__import__", "import_module"}
    if isinstance(func, ast.Attribute):
        return func.attr == "import_module"
    return False


def matches(module: str, banned: str) -> bool:
    return module == banned or module.startswith(banned + ".")


def find_imports(source: str, path: Path, banned: tuple[str, ...]) -> list[ImportHit]:
    tree = ast.parse(source, filename=str(path))
    return [
        ImportHit(path, line, module)
        for line, module in imported_modules(tree)
        if any(matches(module, b) for b in banned)
    ]


def rel(path: Path) -> str:
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.as_posix()
