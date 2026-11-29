"""Per-page route choice (DOC3-overall §3.3). Deterministic; thresholds in config/ingest.yaml.

- tabular and web pages keep their route;
- too little text, or a garbled text layer -> "ocr";
- a borderless-table candidate -> "docling" when enabled, else "vlm" when enabled;
- otherwise "text" (the exact text layer).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final

from amber.core.ingest.config import IngestConfig
from amber.core.ingest.models import PageData, Route

__all__ = ["choose", "garbled_ratio"]

_CID: Final = re.compile(r"\(cid:\d+\)")


def _garbled(ch: str) -> bool:
    return ch == "�" or "" <= ch <= "" or unicodedata.category(ch) == "Cc"


def garbled_ratio(text: str) -> float:
    """Share of non-space characters that are U+FFFD, private-use, control or `(cid:N)`."""
    marked = _CID.sub("�", text)
    chars = [ch for ch in marked if not ch.isspace()]
    if not chars:
        return 0.0
    return sum(1 for ch in chars if _garbled(ch)) / len(chars)


def choose(page: PageData, config: IngestConfig) -> Route:
    if page.route in ("tabular", "web"):
        return page.route
    if page.text_layer_chars < config.min_text_chars:
        return "ocr"
    if garbled_ratio(page.text) > config.max_garbled_ratio:
        return "ocr"
    if any(not table.ruled for table in page.tables):
        if config.docling_enabled:
            return "docling"
        if config.vlm_enabled:
            return "vlm"
    return "text"
