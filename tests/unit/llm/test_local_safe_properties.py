"""local_safe: converted schemas accept only what the full schema accepts, after post-validation.

DOC3-overall §3.7: the down-converter removes nested `$ref`, `prefixItems`, `anyOf` beside
`properties` and min/max on non-integers. The converted schema is what a local server's
constrained decoder sees; the full schema is enforced afterwards in code. Properties checked:

1. every converted schema passes `lint` (it is local-safe);
2. the conversion only relaxes: anything the full schema accepts, the converted schema accepts
   (otherwise constrained decoding would forbid a valid answer);
3. converted-schema acceptance plus `post_validate` is exactly full-schema acceptance.
"""

from __future__ import annotations

from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from jsonschema import Draft202012Validator

from amber.core.llm.local_safe import LocalSafeError, lint, post_validate, to_local_safe

Schema = dict[str, Any]
NAMES = ("a", "b", "c", "d")


def _valid(schema: Schema, instance: Any) -> bool:
    validator: Any = Draft202012Validator(schema)
    return bool(validator.is_valid(instance))


# --- schema strategy ---------------------------------------------------------------------------

_bounds = st.tuples(st.integers(-5, 5), st.integers(0, 10)).map(lambda t: (t[0], t[0] + t[1]))

_leaf: st.SearchStrategy[Schema] = st.one_of(
    st.just({"type": "string"}),
    st.integers(0, 4).map(lambda n: {"type": "string", "maxLength": n}),
    _bounds.map(lambda b: {"type": "integer", "minimum": b[0], "maximum": b[1]}),
    _bounds.map(lambda b: {"type": "number", "minimum": b[0], "maximum": b[1]}),
    _bounds.map(lambda b: {"type": "number", "exclusiveMinimum": b[0]}),
    st.just({"type": "boolean"}),
    st.just({"type": "null"}),
    st.lists(st.sampled_from(["x", "y", "z", 1, None]), min_size=1, max_size=3, unique=True).map(
        lambda v: {"enum": v}
    ),
)


def _object(children: st.SearchStrategy[Schema]) -> st.SearchStrategy[Schema]:
    @st.composite
    def build(draw: st.DrawFn) -> Schema:
        names = draw(st.lists(st.sampled_from(NAMES), min_size=1, max_size=3, unique=True))
        props = {n: draw(children) for n in names}
        node: Schema = {"type": "object", "properties": props}
        required = draw(st.lists(st.sampled_from(names), unique=True))
        if required:
            node["required"] = required
        if draw(st.booleans()):
            node["additionalProperties"] = False
        if draw(st.booleans()):  # anyOf beside properties (pydantic unions of required sets)
            node["anyOf"] = [{"required": [n]} for n in names]
        return node

    return build()


def _array(children: st.SearchStrategy[Schema]) -> st.SearchStrategy[Schema]:
    @st.composite
    def build(draw: st.DrawFn) -> Schema:
        if draw(st.booleans()):
            prefix = draw(st.lists(children, min_size=1, max_size=2))
            node: Schema = {"type": "array", "prefixItems": prefix}
            if draw(st.booleans()):
                node["items"] = False
            return node
        node = {"type": "array", "items": draw(children)}
        if draw(st.booleans()):
            node["maxItems"] = draw(st.integers(0, 3))
        return node

    return build()


def _nullable(children: st.SearchStrategy[Schema]) -> st.SearchStrategy[Schema]:
    return children.map(lambda c: {"anyOf": [c, {"type": "null"}]})


@st.composite
def schemas(draw: st.DrawFn) -> Schema:
    defs = draw(st.dictionaries(st.sampled_from(["D0", "D1"]), _leaf | _object(_leaf), max_size=2))
    refs = [{"$ref": f"#/$defs/{name}"} for name in defs]
    leaves = st.one_of(_leaf, st.sampled_from(refs)) if refs else _leaf
    tree = st.recursive(
        leaves, lambda c: _object(c) | _array(c) | _nullable(c), max_leaves=6
    ).filter(lambda s: s.get("type") == "object")
    root: Schema = draw(tree | _object(leaves))
    if defs:
        root["$defs"] = defs
    return root


# --- instance strategy: mostly near-valid values, plus arbitrary JSON ---------------------------

_json = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(-8, 12)
    | st.sampled_from([0.5, -1.5, 7.25])
    | st.sampled_from(["", "x", "yy", "zzzzz"]),
    lambda c: st.lists(c, max_size=3) | st.dictionaries(st.sampled_from(NAMES), c, max_size=3),
    max_leaves=8,
)


def _resolve(node: Schema, root: Schema) -> Schema:
    while "$ref" in node:
        node = root["$defs"][node["$ref"].rsplit("/", 1)[1]]
    return node


def _instance(node: Schema, root: Schema, depth: int = 0) -> st.SearchStrategy[Any]:
    node = _resolve(node, root)
    if depth > 6:
        return _json
    if "enum" in node:
        return st.sampled_from(node["enum"]) | _json
    if "anyOf" in node and "properties" not in node:
        return st.one_of(*(_instance(n, root, depth + 1) for n in node["anyOf"]))
    kind = node.get("type")
    if kind == "object":
        fields = {k: _instance(v, root, depth + 1) for k, v in node["properties"].items()}
        return st.fixed_dictionaries({}, optional=fields) | _json
    if kind == "array":
        if "prefixItems" in node:
            return st.tuples(*(_instance(n, root, depth + 1) for n in node["prefixItems"])).map(
                list
            )
        return st.lists(_instance(node["items"], root, depth + 1), max_size=4)
    if kind == "integer":
        return st.integers(node.get("minimum", -8) - 2, node.get("maximum", 12) + 2)
    if kind == "number":
        return st.integers(-8, 12) | st.sampled_from([0.5, -1.5, 7.25])
    if kind == "string":
        return st.sampled_from(["", "x", "yy", "zzzzz"])
    if kind == "boolean":
        return st.booleans()
    return _json


@st.composite
def schema_and_instance(draw: st.DrawFn) -> tuple[Schema, Any]:
    schema = draw(schemas())
    return schema, draw(_instance(schema, schema) | _json)


PROPERTY = settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@PROPERTY
@given(schemas())
def test_converted_schema_is_local_safe(schema: Schema) -> None:
    assert lint(to_local_safe(schema)) == []


@PROPERTY
@given(schema_and_instance())
def test_conversion_only_relaxes(case: tuple[Schema, Any]) -> None:
    schema, instance = case
    if _valid(schema, instance):
        assert _valid(to_local_safe(schema), instance)


@PROPERTY
@given(schema_and_instance())
def test_local_acceptance_plus_post_validation_equals_full_acceptance(
    case: tuple[Schema, Any],
) -> None:
    schema, instance = case
    accepted = _valid(to_local_safe(schema), instance) and post_validate(instance, schema) == []
    assert accepted == _valid(schema, instance)


def test_the_generator_produces_valid_instances() -> None:
    """Guard against a vacuous property: some generated instances must be valid."""
    hits = {"valid": 0}

    @settings(max_examples=200, deadline=None)
    @given(schema_and_instance())
    def probe(case: tuple[Schema, Any]) -> None:
        hits["valid"] += _valid(*case)

    probe()
    assert hits["valid"] > 20


# --- each rule, by example ----------------------------------------------------------------------


def test_each_rule_is_applied_and_linted() -> None:
    full: Schema = {
        "$defs": {
            "Money": {"type": "object", "properties": {"amount": {"type": "number", "minimum": 0}}}
        },
        "type": "object",
        "properties": {
            "price": {"$ref": "#/$defs/Money"},
            "pair": {"type": "array", "prefixItems": [{"type": "string"}, {"type": "integer"}]},
            "count": {"type": "integer", "minimum": 0, "maximum": 9},
        },
        "anyOf": [{"required": ["price"]}, {"required": ["pair"]}],
    }
    issues = lint(full)
    assert any("$ref" in i for i in issues)
    assert any("prefixItems" in i for i in issues)
    assert any("anyOf" in i for i in issues)
    assert any("minimum" in i and "number" in i for i in issues)

    safe = to_local_safe(full)
    assert lint(safe) == []
    assert "$defs" not in safe
    assert "anyOf" not in safe
    assert safe["properties"]["price"]["properties"]["amount"] == {"type": "number"}
    assert "prefixItems" not in safe["properties"]["pair"]
    assert safe["properties"]["count"] == {"type": "integer", "minimum": 0, "maximum": 9}
    assert full["properties"]["price"] == {"$ref": "#/$defs/Money"}  # input untouched


def test_recursive_ref_cannot_be_made_local_safe() -> None:
    tree: Schema = {
        "$defs": {
            "Node": {
                "type": "object",
                "properties": {"kids": {"type": "array", "items": {"$ref": "#/$defs/Node"}}},
            }
        },
        "$ref": "#/$defs/Node",
    }
    with pytest.raises(LocalSafeError, match="recursive"):
        to_local_safe(tree)


def test_post_validate_reports_full_schema_errors() -> None:
    full: Schema = {"type": "object", "properties": {"n": {"type": "number", "maximum": 1}}}
    assert post_validate({"n": 0.5}, full) == []
    (error,) = post_validate({"n": 2}, full)
    assert "n" in error
