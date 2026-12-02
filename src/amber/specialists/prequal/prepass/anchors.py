"""Locate configured labels and their values in a scoped document's text layer."""

import re
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Literal

from amber.core.contract import Locator, StrictModel
from amber.core.contract.tasks.prequal import FormFamily
from amber.core.specialist import RunContext
from amber.core.tools import Tool


class FieldCandidate(StrictModel):
    field: str
    raw_text: str
    document_id: str
    locator: Locator
    method: Literal["acroform", "anchor", "table", "ocr"]
    score: Decimal
    form_family: FormFamily | None = None
    row_label: str | None = None


def anchor_extract(
    ctx: RunContext,
    document_id: str,
    form_family: FormFamily,
    labels: Mapping[str, Sequence[str]],
) -> tuple[FieldCandidate, ...]:
    Tool.check_document(ctx, document_id)
    patterns = {
        field: tuple(
            re.compile(
                r"^[ \t]*" + re.escape(label.strip()) + r"[ \t]*:[ \t]*(\S(?:[^\r\n]*\S)?)",
                re.IGNORECASE | re.MULTILINE,
            )
            for label in aliases
            if label.strip()
        )
        for field, aliases in labels.items()
    }
    candidates: dict[tuple[str, int, int, int], FieldCandidate] = {}
    for number in range(1, ctx.docs.page_count(document_id) + 1):
        page = ctx.docs.page(document_id, number)
        method = "ocr" if page.route == "ocr" else "anchor"
        for field, aliases in patterns.items():
            for pattern in aliases:
                for match in pattern.finditer(page.text):
                    start, end = match.span(1)
                    candidates[field, number, start, end] = FieldCandidate(
                        field=field,
                        raw_text=match[1],
                        document_id=document_id,
                        locator=Locator(page=number, bbox=None, char_span=(start, end)),
                        method=method,
                        score=Decimal(1),
                        form_family=form_family,
                    )
    return tuple(candidates.values())
