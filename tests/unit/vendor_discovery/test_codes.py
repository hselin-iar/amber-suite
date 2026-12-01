from pathlib import Path

import pytest
from pydantic import ValidationError

from amber.core.contract.tasks.vendor_discovery import Need
from amber.specialists.vendor_discovery.config import SectionRow, load_config
from amber.specialists.vendor_discovery.domain.codes import map_need

ROOT = Path(__file__).resolve().parents[3]


def test_code_rows_require_status_and_hash_is_stable() -> None:
    config = load_config(ROOT / "config")
    assert config.config_hash == load_config(ROOT / "config").config_hash
    with pytest.raises(ValidationError, match="status"):
        SectionRow.model_validate({"equipment_class": "ats", "source": "DOC3"})


def test_proposed_class_from_prefix_requires_review() -> None:
    config = load_config(ROOT / "config")
    need = Need(kind="PRODUCT_CLASS", spec_section="26 36 13", scope_summary="Transfer switch")
    result = map_need(need, config.codes)
    assert result.equipment_class == "ats"
    assert result.ambiguous
