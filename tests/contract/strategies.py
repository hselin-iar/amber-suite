"""Hypothesis strategies derived from the contract models' own annotations."""

from __future__ import annotations

import types
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from hypothesis import strategies as st
from pydantic import BaseModel, ValidationError
from pydantic.fields import FieldInfo

JSON_SCALARS: st.SearchStrategy[Any] = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(2**53), max_value=2**53),
    st.text(max_size=12),
)
JSON_VALUES: st.SearchStrategy[Any] = st.recursive(
    JSON_SCALARS,
    lambda inner: st.one_of(
        st.lists(inner, max_size=2), st.dictionaries(st.text(max_size=6), inner, max_size=2)
    ),
    max_leaves=4,
)


def _constraints(metadata: list[Any]) -> tuple[str | None, int | None]:
    pattern: str | None = None
    ge: int | None = None
    for item in metadata:
        pattern = getattr(item, "pattern", None) or pattern
        if getattr(item, "ge", None) is not None:
            ge = item.ge
    return pattern, ge


def for_type(tp: Any, metadata: list[Any] | None = None) -> st.SearchStrategy[Any]:
    metadata = list(metadata or [])
    origin = get_origin(tp)
    if origin is Annotated:
        inner, *extra = get_args(tp)
        return for_type(inner, metadata + extra)
    alias_value: Any = getattr(tp, "__value__", None)
    if alias_value is not None:
        return for_type(alias_value, metadata)
    if origin is Literal:
        return st.sampled_from(get_args(tp))
    if origin in (Union, types.UnionType):
        return st.one_of(*(for_type(arg, metadata) for arg in get_args(tp)))
    if origin is list:
        (item,) = get_args(tp)
        return st.lists(for_type(item), max_size=2)
    if origin is tuple:
        args = get_args(tp)
        if len(args) == 2 and args[1] is Ellipsis:
            return st.lists(for_type(args[0]), max_size=2).map(tuple)
        return st.tuples(*(for_type(a) for a in args))
    if origin is dict:
        _, value = get_args(tp)
        return st.dictionaries(st.text(max_size=6), for_type(value), max_size=2)
    if tp is Any:
        return JSON_VALUES
    if tp is type(None):
        return st.none()
    if isinstance(tp, type) and issubclass(tp, Enum):
        return st.sampled_from(list(tp))
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        return for_model(tp)
    pattern, ge = _constraints(metadata)
    if tp is str:
        return st.from_regex(pattern, fullmatch=True) if pattern else st.text(max_size=12)
    if tp is bool:
        return st.booleans()
    if tp is int:
        return st.integers(min_value=ge if ge is not None else -(2**31), max_value=2**31)
    if tp is float:
        return st.floats(allow_nan=False, allow_infinity=False, width=32)
    if tp is Decimal:
        return st.decimals(
            allow_nan=False, allow_infinity=False, places=4, min_value=-(10**6), max_value=10**6
        )
    if tp is datetime:
        return st.datetimes()
    if tp is date:
        return st.dates()
    raise NotImplementedError(f"no strategy for {tp!r}")


def _field_strategy(info: FieldInfo) -> st.SearchStrategy[Any]:
    return for_type(info.annotation, info.metadata)


def _validated[M: BaseModel](model: type[M], data: dict[str, Any]) -> M | None:
    try:
        return model.model_validate(data)
    except ValidationError:
        return None


def for_model[M: BaseModel](model: type[M]) -> st.SearchStrategy[M]:
    """Instances of `model`: required fields always, optional ones sometimes."""

    @st.composite
    def build(draw: st.DrawFn) -> M | None:
        data: dict[str, Any] = {}
        for name, info in model.model_fields.items():
            key = info.alias or name
            if info.is_required() or draw(st.booleans()):
                data[key] = draw(_field_strategy(info))
        return _validated(model, data)

    return build().filter(lambda m: m is not None).map(lambda m: _require(m))


def _require[M](value: M | None) -> M:
    assert value is not None
    return value
