"""Locate conflicting text layers inside recognized document fields."""

from collections import defaultdict
from collections.abc import Sequence

from amber.core.contract import Locator, StrictModel
from amber.core.ingest import BBox, PageData, Token
from amber.specialists.prequal.prepass.anchors import FieldCandidate


class AlterationSignal(StrictModel):
    document_id: str
    page: int
    signal: str
    locator: Locator
    field: str


def _inside(container: BBox, token: BBox) -> bool:
    x0, top, x1, bottom = container
    tx0, ttop, tx1, tbottom = token
    return x0 <= tx0 < tx1 <= x1 and top <= ttop < tbottom <= bottom


def detect_alteration_signals(
    page: PageData, candidates: Sequence[FieldCandidate]
) -> tuple[AlterationSignal, ...]:
    if page.route != "text":
        return ()
    layers: dict[BBox, list[Token]] = defaultdict(list)
    for token in page.tokens:
        if token.bbox is not None and token.char_span is not None and token.data_class is None:
            layers[token.bbox].append(token)

    signals: list[AlterationSignal] = []
    for box, tokens in layers.items():
        if len({token.text for token in tokens}) < 2:
            continue
        for field in candidates:
            locator = field.locator
            if locator.page != page.page_no:
                continue
            span = locator.char_span
            if span is not None:
                start, end = span
                located = any(
                    start <= left < right <= end
                    for token in tokens
                    if token.char_span is not None
                    for left, right in (token.char_span,)
                )
            else:
                located = locator.bbox is not None and _inside(locator.bbox, box)
            if located:
                signals.append(
                    AlterationSignal(
                        document_id=page.document_id,
                        page=page.page_no,
                        signal="text_over_text",
                        locator=Locator(
                            page=page.page_no,
                            bbox=box,
                            char_span=span or tokens[0].char_span,
                        ),
                        field=field.field,
                    )
                )
    return tuple(signals)
