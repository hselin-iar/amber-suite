"""Quarantine instruction-like text and hidden runs before extracting names."""

from collections.abc import Sequence
from pathlib import Path

import yaml
from pydantic import TypeAdapter

from amber.core.ingest import DocumentRecord, PageData, load_ingest_config, scan_issues
from amber.core.specialist import RunContext
from amber.specialists.vendor_discovery.rules.quarantine import Signal, scan_page

_PATTERNS = (
    Path(__file__).resolve().parents[5] / "config" / "vendor_discovery" / "injection_patterns.yaml"
)
_PATTERN_SCHEMA = TypeAdapter(dict[Signal, list[str]])


def scan_source(
    ctx: RunContext,
    document: DocumentRecord,
    pages: Sequence[PageData],
    *,
    is_pdf: bool,
) -> Signal | None:
    if is_pdf and document.path is not None:
        issues = scan_issues(
            document, ctx.docs.open_original(document.document_id), load_ingest_config()
        )
        if any(issue.kind == "hidden_text_present" for issue in issues):
            return "hidden"
    patterns = _PATTERN_SCHEMA.validate_python(yaml.safe_load(_PATTERNS.read_bytes()))
    for page in pages:
        signal = scan_page(page.text, patterns)
        if signal is not None:
            return signal
    return None
