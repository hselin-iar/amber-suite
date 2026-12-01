"""docxtpl -> DOCX for Word-origin documents.

Byte-stable: core properties are pinned, and the package is re-zipped with fixed entry
timestamps, `[Content_Types].xml` first and the rest sorted, at a fixed compression level.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

__all__ = ["render_docx"]

_FIXED_TIME = datetime(2000, 1, 1, tzinfo=UTC)
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)
_CONTENT_TYPES = "[Content_Types].xml"


def render_docx(template: Path | str | bytes, context: Mapping[str, Any]) -> bytes:
    """Render a docxtpl `template` (path or bytes) with `context`; values are XML-escaped."""
    from docxtpl import DocxTemplate  # pyright: ignore[reportMissingTypeStubs]

    source = io.BytesIO(template) if isinstance(template, bytes) else str(template)
    doc = DocxTemplate(source)
    doc.render(dict(context), autoescape=True)
    props = doc.core_properties
    props.author = "amber-generator"
    props.last_modified_by = "amber-generator"
    props.created = _FIXED_TIME
    props.modified = _FIXED_TIME
    props.last_printed = _FIXED_TIME
    props.revision = 1
    raw = io.BytesIO()
    doc.save(raw)  # pyright: ignore[reportUnknownMemberType]
    return _normalise_zip(raw.getvalue())


def _normalise_zip(data: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(data)) as src:
        entries = {info.filename: src.read(info) for info in src.infolist()}
    order = sorted(entries, key=lambda name: (name != _CONTENT_TYPES, name))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        for name in order:
            info = zipfile.ZipInfo(name, date_time=_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o600 << 16
            dst.writestr(info, entries[name], compresslevel=6)
    return out.getvalue()
