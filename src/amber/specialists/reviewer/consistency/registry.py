"""`ConsistencyRegistry` (YAML -> rows), indexed by (specialist_id, type) (§P.3.3, §P.8) — pure."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import ConfigDict, Field, model_validator

from amber.core.contract.base import SpecialistId, StrictModel
from amber.core.contract.tasks.reviewer import SubjectKind
from amber.specialists.reviewer.domain.paths import type_matches

__all__ = [
    "ConsistencyRegistry",
    "ConsistencyRow",
    "NormaliserName",
    "Side",
    "SideFilter",
    "SkipWhen",
]

NormaliserName = Literal["iso_date", "enum", "id", "days", "name", "compat", "none"]


class _Row(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SideFilter(_Row):
    path: str
    in_setting: str
    """Rule-pack key holding the allowed values (e.g. consistency.legal_name_fields)."""


class Side(_Row):
    specialist_id: SpecialistId
    types: list[str] = Field(min_length=1)
    value_path: str
    align_paths: list[str] = Field(default_factory=lambda: list[str]())
    ref_path: str | None = None
    """Holds the other side's finding_id (align: ref)."""
    each: str | None = None
    """List path; value/ref/basis paths starting `@.` are read per element."""
    basis: dict[str, str] = Field(default_factory=lambda: dict[str, str]())
    filter: SideFilter | None = None

    def matches(self, specialist_id: str | None, type_: str) -> bool:
        return specialist_id == self.specialist_id and any(
            type_matches(p, type_) for p in self.types
        )


class SkipWhen(_Row):
    specialist_id: SpecialistId
    type: str
    align_paths: list[str] = Field(min_length=1)


class ConsistencyRow(_Row):
    row_id: str = Field(pattern=r"^CC-\d{2}$")
    field_key: str
    subject_kinds: list[SubjectKind] = Field(min_length=1)
    mode: Literal["compare", "interpret_only"]
    normaliser: NormaliserName
    unit: str | None = None
    unknown_values: list[str] = Field(default_factory=lambda: list[str]())
    follow_redirects: bool = False
    compat: dict[str, list[str]] | None = None
    align: Literal["same_key", "ref", "subject"]
    side_a: Side
    sides_b: list[Side] = Field(min_length=1)
    skip_when: SkipWhen | None = None
    on_mismatch: Literal["cross_specialist_inconsistency"] | None = None
    doc3_status: dict[str, str]

    @model_validator(mode="after")
    def _shape(self) -> ConsistencyRow:
        for b in self.sides_b:
            if self.align == "same_key" and (
                not self.side_a.align_paths or len(b.align_paths) != len(self.side_a.align_paths)
            ):
                raise ValueError(f"{self.row_id}: same_key needs matching align_paths")
            if self.align == "ref" and (self.side_a.ref_path is None) == (b.ref_path is None):
                raise ValueError(f"{self.row_id}: ref needs a ref_path on exactly one side")
        if self.normaliser == "compat" and not self.compat:
            raise ValueError(f"{self.row_id}: compat normaliser needs a compat matrix")
        if self.mode == "interpret_only" and self.on_mismatch is not None:
            raise ValueError(f"{self.row_id}: interpret_only rows never flag in code")
        return self

    @property
    def key(self) -> str:
        return f"{self.row_id}:{self.field_key}"


class ConsistencyRegistry(_Row):
    version: str
    basis: str = Field(min_length=1)
    rows: list[ConsistencyRow] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> ConsistencyRegistry:
        keys = [r.key for r in self.rows]
        fields = [r.field_key for r in self.rows]
        if len(set(keys)) != len(keys) or len(set(fields)) != len(fields):
            raise ValueError("registry rows need unique (row_id, field_key) and field_key")
        return self

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> ConsistencyRegistry:
        return cls.model_validate(dict(data))

    @property
    def field_keys(self) -> frozenset[str]:
        return frozenset(r.field_key for r in self.rows)

    def rows_for(self, specialist_id: str | None, type_: str) -> list[ConsistencyRow]:
        """Rows where (specialist, type) is side A or a side B."""
        return [
            r
            for r in self.rows
            if r.side_a.matches(specialist_id, type_)
            or any(b.matches(specialist_id, type_) for b in r.sides_b)
        ]
