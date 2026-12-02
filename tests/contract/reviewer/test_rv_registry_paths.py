"""Row 4 (DOC3-RC §P.3.3, §P.13): every finished registry path resolves against the producer's
payload models. Producers' models are imported here, in the test only (never in src/). Sides whose
producer is unbuilt (schedule_risk, B5) or whose path is not in the producer's finished models
(`doc3_status: pending`) are skipped with the reason."""

from __future__ import annotations

import importlib
import re
import types
from typing import Any, Union, get_args, get_origin

import pytest
from pydantic import BaseModel

from amber.specialists.reviewer.config import ReviewerConfig
from amber.specialists.reviewer.consistency.registry import ConsistencyRow, Side
from amber.specialists.reviewer.domain.paths import type_matches

CFG = ReviewerConfig.load()


def _models(specialist: str) -> dict[str, type[BaseModel]]:
    if specialist == "vendor_prequalification":
        return dict(importlib.import_module("amber.core.contract.tasks.prequal").PAYLOAD_MODELS)
    if specialist == "vendor_discovery":
        mod = importlib.import_module("amber.core.contract.tasks.vendor_discovery")
        return dict(mod.PAYLOAD_MODELS)
    if specialist == "bid_leveling":
        return dict(
            importlib.import_module("amber.core.contract.tasks.bid_leveling").PAYLOAD_MODELS
        )
    if specialist == "product_discovery":
        mod = importlib.import_module("amber.core.contract.tasks.product_discovery")
        return dict(mod.PAYLOAD_MODELS)
    if specialist == "spec_submittal_compliance":
        mod = importlib.import_module("amber.core.contract.tasks.compliance")
        return dict(mod.PAYLOAD_BY_TYPE)
    if specialist == "lead_time_prediction":
        # lead_time exports no PAYLOAD_MODELS map: the registry's two types by model name.
        mod = importlib.import_module("amber.core.contract.tasks.lead_time")
        return {
            "lead_time_estimate": mod.LeadTimeEstimatePayload,
            "needby_exceedance": mod.NeedbyExceedancePayload,
        }
    pytest.skip(f"B5 unbuilt: {specialist} has no tasks module on this base")


def _value_aliases(specialist: str) -> set[str]:
    """Value fields a producer emits beside its payload fields (declared constants)."""
    if specialist == "bid_leveling":
        bl_ids = importlib.import_module("amber.specialists.bid_leveling.ids")
        return {v for k, v in vars(bl_ids).items() if k.startswith("VF_") and isinstance(v, str)}
    return set()


def _unwrap(tp: Any) -> Any:
    """Optional[X] -> X."""
    if get_origin(tp) in (Union, types.UnionType):
        args = [a for a in get_args(tp) if a is not type(None)]
        return args[0] if len(args) == 1 else tp
    return tp


_SEG = re.compile(r"^(?P<key>[A-Za-z_][A-Za-z0-9_]*)?(?:\[(?P<sel>[^\]]*)\])?$")


def _walk(tp: Any, segments: list[str]) -> bool:
    """True when the dotted segments resolve through pydantic fields; an opaque container
    (dict, object, Any) accepts the rest."""
    for i, segment in enumerate(segments):
        tp = _unwrap(tp)
        match = _SEG.match(segment)
        assert match is not None, segment
        key, sel = match["key"], match["sel"]
        if key is not None:
            if not (isinstance(tp, type) and issubclass(tp, BaseModel)):
                return tp in (Any, object) or get_origin(tp) is dict or tp is dict
            field = tp.model_fields.get(key)
            if field is None:
                return False
            tp = _unwrap(field.annotation)
        if sel is not None:
            if get_origin(tp) is not list:
                return False
            tp = get_args(tp)[0]
            if sel not in ("*",):
                name = sel.partition("=")[0]
                inner = _unwrap(tp)
                if isinstance(inner, type) and issubclass(inner, BaseModel):
                    if name not in inner.model_fields:
                        return False
                elif get_origin(inner) is not dict and inner not in (Any, object):
                    return False
        if i == len(segments) - 1:
            return True
    return True


def _resolves(model: type[BaseModel], path: str, element: Any, aliases: set[str]) -> bool:
    if path.startswith("@."):
        return element is not None and _walk(element, path.removeprefix("@.").split("."))
    if path.startswith("payload."):
        return _walk(model, path.removeprefix("payload.").split("."))
    m = re.fullmatch(r"values\[field=(\w+)\]\.value", path)
    if m:
        return m[1] in model.model_fields or m[1] in aliases
    return path == "finding_id"


def _each_type(model: type[BaseModel], each: str | None) -> Any:
    if each is None:
        return None
    assert each.startswith("payload.")
    segments = each.removeprefix("payload.").split(".")
    tp: Any = model
    for segment in segments:
        match = _SEG.match(segment)
        assert match is not None
        tp = _unwrap(tp)
        tp = _unwrap(tp.model_fields[match["key"]].annotation)
        if match["sel"] is not None:
            tp = get_args(tp)[0]
    return tp


def _sides() -> list[tuple[str, ConsistencyRow, Side, str]]:
    out: list[tuple[str, ConsistencyRow, Side, str]] = []
    for row in CFG.registry.rows:
        out.append((f"{row.key}:a", row, row.side_a, row.doc3_status["a"]))
        out.extend(
            (f"{row.key}:b{i}", row, s, row.doc3_status["b"]) for i, s in enumerate(row.sides_b)
        )
    return out


SIDES = _sides()


@pytest.mark.parametrize(("name", "row", "side", "status"), SIDES, ids=[s[0] for s in SIDES])
def test_registry_paths_exist(name: str, row: ConsistencyRow, side: Side, status: str) -> None:
    if status == "pending":
        pytest.skip(f"{name}: path not in the producer's finished models (doc3_status pending)")
    models = _models(side.specialist_id)
    aliases = _value_aliases(side.specialist_id)
    matched = [t for t in models if any(type_matches(p, t) for p in side.types)]
    assert matched, f"{name}: no producer type matches {side.types} (E27)"
    for type_ in matched:
        model = models[type_]
        element = _each_type(model, side.each)
        paths = [side.value_path, *side.align_paths, *side.basis.values()]
        paths += [side.ref_path] if side.ref_path else []
        paths += [side.filter.path] if side.filter else []
        missing = [p for p in paths if not _resolves(model, p, element, aliases)]
        assert not missing, f"{name} {type_}: unresolved {missing}"


def test_pending_rows_are_named() -> None:
    pending = [n for n, _, _, s in SIDES if s == "pending"]
    assert pending == ["CC-09:verdict_vs_line_status:a"]
