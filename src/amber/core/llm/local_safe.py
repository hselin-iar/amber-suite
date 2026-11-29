"""Local-safe schema down-converter, lint and post-validation (DOC3-overall §3.7).

A local server's constrained decoder (llama-server + llguidance) gets a simplified schema:
no nested `$ref` (all references inlined), no `prefixItems`, no `anyOf` beside `properties`,
and min/max bounds only on integers. Every rule only drops a constraint, so the converted
schema accepts everything the full schema accepts; `post_validate` then enforces the full
schema in code. Together they accept exactly what the full schema accepts.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any, cast

from jsonschema import Draft202012Validator

__all__ = ["LocalSafeError", "lint", "post_validate", "to_local_safe"]

Schema = dict[str, Any]

_NUMERIC_BOUNDS = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf")
_SCHEMA_LISTS = ("anyOf", "oneOf", "allOf", "prefixItems")
_SCHEMA_MAPS = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas")
_SCHEMA_VALUES = (
    "items",
    "additionalProperties",
    "not",
    "contains",
    "propertyNames",
    "if",
    "then",
    "else",
    "unevaluatedItems",
    "unevaluatedProperties",
)


class LocalSafeError(ValueError):
    """The schema cannot be made local-safe (a recursive `$ref` cannot be inlined)."""


def _children(node: Schema) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    for key in _SCHEMA_LISTS:
        for i, child in enumerate(cast(list[Any], node.get(key) or [])):
            out.append((f"{key}[{i}]", child))
    for key in _SCHEMA_MAPS:
        for name, child in cast(dict[str, Any], node.get(key) or {}).items():
            out.append((f"{key}.{name}", child))
    for key in _SCHEMA_VALUES:
        if key in node:
            out.append((key, node[key]))
    return out


def _is_integer_only(node: Schema) -> bool:
    kind = node.get("type")
    return kind == "integer" or (
        isinstance(kind, list) and set(cast(list[str], kind)) <= {"integer", "null"}
    )


def lint(schema: Mapping[str, Any]) -> list[str]:
    """Every local-safe rule the schema breaks, as `path: rule` strings (empty = local-safe)."""
    issues: list[str] = []

    def walk(node: Any, path: str) -> None:
        if not isinstance(node, dict):
            return
        n = cast(Schema, node)
        if "$ref" in n:
            issues.append(f"{path}: $ref (inline it)")
        if "$defs" in n or "definitions" in n:
            issues.append(f"{path}: $defs (inline it)")
        if "prefixItems" in n:
            issues.append(f"{path}: prefixItems")
        if "anyOf" in n and "properties" in n:
            issues.append(f"{path}: anyOf beside properties")
        if not _is_integer_only(n):
            for bound in _NUMERIC_BOUNDS:
                if bound in n:
                    issues.append(
                        f"{path}: {bound} on non-integer type {n.get('type', 'any')} (number)"
                    )
        for key, child in _children(n):
            walk(child, f"{path}.{key}")

    walk(dict(schema), "$")
    return issues


def _resolve(ref: str, root: Schema) -> Schema:
    if not ref.startswith("#/"):
        raise LocalSafeError(f"only local references can be inlined: {ref}")
    node: Any = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            raise LocalSafeError(f"unresolvable reference {ref}")
        node = cast(Schema, node)[part]
    if not isinstance(node, dict):
        raise LocalSafeError(f"reference {ref} is not a schema")
    return cast(Schema, node)


_NON_MONOTONE = ("not", "if", "then", "else", "unevaluatedItems", "unevaluatedProperties")
"""Dropped, not converted: relaxing inside them can make the outer schema stricter."""


def to_local_safe(schema: Mapping[str, Any]) -> Schema:
    """A relaxed copy of `schema` that passes `lint`. The input is not modified.

    Every step only removes constraints: references are inlined (siblings joined by `allOf`),
    `oneOf` becomes `anyOf`, and keywords whose relaxation is not monotone are dropped.
    """
    root = copy.deepcopy(dict(schema))

    def convert(node: Any, stack: tuple[str, ...]) -> Any:
        if not isinstance(node, dict):
            return node
        n = dict(cast(Schema, node))
        n.pop("$defs", None)
        n.pop("definitions", None)
        if "$ref" in n:
            ref = cast(str, n.pop("$ref"))
            if ref in stack:
                raise LocalSafeError(f"recursive reference {ref} cannot be inlined")
            target = convert(_resolve(ref, root), (*stack, ref))
            return {"allOf": [target, convert(n, stack)]} if n else target
        for key in _NON_MONOTONE:
            n.pop(key, None)
        if "oneOf" in n:
            n["anyOf"] = [*cast(list[Any], n.get("anyOf", [])), *cast(list[Any], n.pop("oneOf"))]
        if "prefixItems" in n:
            n.pop("prefixItems")
            n.pop("items", None)  # `items` after prefixItems constrains only the tail
        if "anyOf" in n and "properties" in n:
            n.pop("anyOf")
        if not _is_integer_only(n):
            for bound in _NUMERIC_BOUNDS:
                n.pop(bound, None)
        for key in _SCHEMA_LISTS:
            if key in n:
                n[key] = [convert(child, stack) for child in cast(list[Any], n[key])]
        for key in _SCHEMA_MAPS:
            if key in n:
                n[key] = {k: convert(v, stack) for k, v in cast(dict[str, Any], n[key]).items()}
        for key in _SCHEMA_VALUES:
            if key in n:
                n[key] = convert(n[key], stack)
        return n

    return cast(Schema, convert(root, ()))


def post_validate(instance: Any, full_schema: Mapping[str, Any]) -> list[str]:
    """Errors of `instance` against the full schema, as `path: message` (empty = valid)."""
    validator: Any = Draft202012Validator(dict(full_schema))
    errors = sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path))
    return [f"{e.json_path}: {e.message}" for e in errors]
