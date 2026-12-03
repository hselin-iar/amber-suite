"""Classify recognized form families and editions by explicit text markers."""

from collections.abc import Sequence
from pathlib import Path
from typing import cast

import yaml

from amber.core.contract import StrictModel
from amber.core.contract.tasks.prequal import DocClass, FormFamily


class FormEdition(StrictModel):
    markers: tuple[str, ...]
    anchors: dict[str, tuple[str, ...]]
    widgets: dict[str, str]


class FormLayout(StrictModel):
    form_family: FormFamily
    doc_class: DocClass
    title_markers: tuple[str, ...]
    editions: dict[str, FormEdition]


def load_form_families(directory: Path) -> tuple[FormLayout, ...]:
    layouts: dict[FormFamily, FormLayout] = {}
    for path in sorted(directory.glob("*.yaml")):
        data = cast(object, yaml.safe_load(path.read_bytes()))  # pyright: ignore[reportUnknownMemberType]
        layout = FormLayout.model_validate(data)
        if layout.form_family in layouts:
            raise ValueError(f"Duplicate pre-qualification form family: {layout.form_family}")
        layouts[layout.form_family] = layout
    return tuple(layouts.values())


def classify_form(
    page_texts: Sequence[str], layouts: Sequence[FormLayout]
) -> tuple[FormLayout | None, str | None]:
    text = "\n".join(page_texts).casefold()
    matched = [
        layout
        for layout in layouts
        if any(marker and marker.casefold() in text for marker in layout.title_markers)
    ]
    if len(matched) != 1:
        return None, None
    layout = matched[0]
    editions = [
        edition
        for edition, spec in layout.editions.items()
        if any(marker and marker.casefold() in text for marker in spec.markers)
    ]
    return layout, editions[0] if len(editions) == 1 else None
