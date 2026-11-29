from __future__ import annotations

import re
from pathlib import Path

import pytest

from amber.core.ingest import (
    DEFAULT_CONFIG_PATH,
    IngestConfigError,
    load_ingest_config,
    load_ingest_values,
)


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "ingest.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def _replace(old: str, new: str, tmp_path: Path) -> Path:
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")
    assert old in text
    return _write(tmp_path, text.replace(old, new, 1))


def test_committed_config_loads_with_defaults() -> None:
    config = load_ingest_config()
    assert config.ocr_dpi == 300
    assert config.ui_dpi == 150
    assert config.docling_enabled is False
    assert config.vlm_enabled is False
    assert "bid" in config.price_doc_types


def test_verifier_block_is_validated_and_readable() -> None:
    assert load_ingest_values()["verifier"]["prose_min_token_set_ratio"] == 90


def test_value_without_basis_fails(tmp_path: Path) -> None:
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")
    entry = re.search(r"  min_text_chars:\n    value: 20\n    basis: .*\n", text)
    assert entry is not None
    path = _write(tmp_path, text.replace(entry.group(0), "  min_text_chars: 20\n"))
    with pytest.raises(IngestConfigError, match="min_text_chars has no basis"):
        load_ingest_config(path)


def test_empty_basis_fails(tmp_path: Path) -> None:
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8") + (
        "extra_section:\n  thing:\n    value: 1\n    basis: '  '\n"
    )
    with pytest.raises(IngestConfigError, match="empty basis"):
        load_ingest_config(_write(tmp_path, text))


def test_unread_section_still_needs_basis(tmp_path: Path) -> None:
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8") + "verifier2:\n  ratio: 90\n"
    with pytest.raises(IngestConfigError, match="no basis"):
        load_ingest_values(_write(tmp_path, text))


def test_wrong_type_fails(tmp_path: Path) -> None:
    path = _replace("    value: 300\n", "    value: '300'\n", tmp_path)
    with pytest.raises(IngestConfigError, match=r"ocr\.dpi must be int"):
        load_ingest_config(path)


def test_missing_key_fails(tmp_path: Path) -> None:
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")
    start = text.index("  min_confidence:")
    end = text.index("render:")
    with pytest.raises(IngestConfigError, match=r"missing ocr\.min_confidence"):
        load_ingest_config(_write(tmp_path, text[:start] + text[end:]))


def test_unknown_key_in_ingest_section_fails(tmp_path: Path) -> None:
    path = _replace("ocr:\n", "ocr:\n  typo_dpi:\n    value: 1\n    basis: 'x'\n", tmp_path)
    with pytest.raises(IngestConfigError, match="unknown keys in ocr"):
        load_ingest_config(path)
