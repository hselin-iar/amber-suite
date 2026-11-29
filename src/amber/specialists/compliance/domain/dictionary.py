from pathlib import Path
import re
from decimal import Decimal
from typing import Literal

import yaml
from pydantic import Field

from amber.core.contract.tasks.compliance import EquipmentClass
from amber.core.contract.tasks.compliance import StrictModel


class DictionaryEntry(StrictModel):
    parameter: str
    param_code: str
    quantity_kind: str
    canonical_unit: str | None
    better_direction: Literal["higher", "lower", "none"]
    condition_keys: list[str]
    safety_class: bool
    abs_tol: Decimal = Decimal(0)
    synonyms: list[str]
    equipment_classes: list[EquipmentClass] | Literal["all"]


def lookup(term: str, equipment_class: EquipmentClass, entries: list[DictionaryEntry]) -> list[DictionaryEntry]:
    normalized = _normalize(term)
    matches = [
        entry
        for entry in entries
        if _applies(entry, equipment_class)
        and any(synonym.casefold() == term.casefold() for synonym in entry.synonyms)
    ]
    if matches:
        return matches
    return [
        entry
        for entry in entries
        if _applies(entry, equipment_class)
        and normalized in {_normalize(synonym) for synonym in entry.synonyms}
    ]


def load(path: str | Path) -> tuple[list[DictionaryEntry], str]:
    raw = Path(path).read_text(encoding="utf-8")
    document = yaml.safe_load(raw)
    if not isinstance(document, dict) or not isinstance(document.get("entries"), list):
        raise ValueError("compliance dictionary must contain an entries list")
    entries = []
    for raw_entry in document["entries"]:
        entry = dict(raw_entry)
        basis = entry.pop("basis", None)
        if not basis:
            raise ValueError("each compliance dictionary entry requires a basis")
        if basis == "no_public_default" and entry.get("tune") != "on dev":
            raise ValueError("entries without a public default must be marked tune: on dev")
        entry.pop("tune", None)
        entries.append(DictionaryEntry.model_validate(entry))
    if len({entry.param_code for entry in entries}) != len(entries):
        raise ValueError("compliance dictionary param_code values must be unique")
    for index, left in enumerate(entries):
        left_synonyms = {_normalize(synonym) for synonym in left.synonyms}
        for right in entries[index + 1 :]:
            if left.parameter == right.parameter:
                continue
            if not _equipment_classes_overlap(left, right):
                continue
            right_synonyms = {_normalize(synonym) for synonym in right.synonyms}
            duplicate = sorted(left_synonyms & right_synonyms)
            if duplicate:
                raise ValueError(
                    f"duplicate synonym across parameters: {left.parameter} and "
                    f"{right.parameter}: {duplicate[0]}"
                )
    version = str(document.get("version", "")).strip()
    if not version:
        raise ValueError("compliance dictionary version is required")
    return entries, version


def _applies(entry: DictionaryEntry, equipment_class: EquipmentClass) -> bool:
    return entry.equipment_classes == "all" or equipment_class in entry.equipment_classes


def _equipment_classes_overlap(
    left: DictionaryEntry, right: DictionaryEntry
) -> bool:
    if left.equipment_classes == "all" or right.equipment_classes == "all":
        return True
    return bool(set(left.equipment_classes) & set(right.equipment_classes))


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()
