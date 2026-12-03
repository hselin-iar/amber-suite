"""Read configured PDF widgets whose values the page text independently confirms."""

import re
from collections.abc import Mapping
from decimal import Decimal

from pypdf import PdfReader
from pypdf.generic import DictionaryObject, IndirectObject, TextStringObject

from amber.core.contract import Locator
from amber.core.contract.tasks.prequal import FormFamily
from amber.core.specialist import RunContext
from amber.core.tools import Tool
from amber.specialists.prequal.prepass.anchors import FieldCandidate


def _text_field(widget: DictionaryObject) -> tuple[str, str] | None:
    parent = widget.get("/Parent")
    field = parent.get_object() if isinstance(parent, IndirectObject) else parent
    inherited = field if isinstance(field, DictionaryObject) else widget
    name = widget.get("/T") or inherited.get("/T")
    value = widget.get("/V") or inherited.get("/V")
    if not isinstance(name, TextStringObject) or not isinstance(value, TextStringObject):
        return None
    text = value.strip()
    return (str(name), text) if text else None


def acroform_extract(
    ctx: RunContext,
    document_id: str,
    form_family: FormFamily,
    fields: Mapping[str, str],
) -> tuple[FieldCandidate, ...]:
    Tool.check_document(ctx, document_id)
    path = ctx.docs.open_original(document_id)
    candidates: dict[tuple[str, int, int, int], FieldCandidate] = {}
    with path.open("rb") as stream:
        reader = PdfReader(stream)
        if reader.is_encrypted:
            return ()
        page_count = ctx.docs.page_count(document_id)
        for page_number, page in enumerate(reader.pages, 1):
            if page_number > page_count:
                break
            text = ctx.docs.page(document_id, page_number).text
            for ref in page.annotations or ():
                widget = ref.get_object() if isinstance(ref, IndirectObject) else ref
                if not isinstance(widget, DictionaryObject) or widget.get("/Subtype") != "/Widget":
                    continue
                candidate = _text_field(widget)
                if candidate is None:
                    continue
                name, value = candidate
                field = fields.get(name)
                if field is None:
                    continue
                hits = list(re.finditer(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text))
                if len(hits) != 1:
                    continue
                start, end = hits[0].span()
                candidates[field, page_number, start, end] = FieldCandidate(
                    field=field,
                    raw_text=value,
                    document_id=document_id,
                    locator=Locator(page=page_number, bbox=None, char_span=(start, end)),
                    method="acroform",
                    score=Decimal(1),
                    form_family=form_family,
                )
    return tuple(candidates.values())
