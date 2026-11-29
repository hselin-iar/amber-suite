from pathlib import Path

import pytest

from amber.specialists.lead_time.config import load_config

ROOT = Path(__file__).resolve().parents[3] / "config"


def test_config_hash_and_review_placeholders() -> None:
    config = load_config(ROOT)
    assert len(config.config_hash) == 64
    assert config.rule_pack_version == f"lt-1.1.0+{config.config_hash[:8]}"
    assert config.rule_pack["months_to_days"].value == 30.44
    assert config.rule_pack["open_end_factor"].basis == "no_public_default"
    assert config.rule_pack["open_end_factor"].value is None
    assert config.stage_defaults["acceptance_days"].value is None
    assert config.pool_method.default == "linear_pool"


def test_config_hash_changes_and_missing_basis_fails(tmp_path: Path) -> None:
    first = load_config(ROOT)
    for name in first.file_hashes:
        destination = tmp_path / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((ROOT / name).read_bytes())
    rule_pack = tmp_path / "rulepacks/lead_time.yaml"
    raw = rule_pack.read_text(encoding="utf-8")
    rule_pack.write_text(raw + "\n# changed file\n", encoding="utf-8")
    assert load_config(tmp_path).config_hash != first.config_hash
    rule_pack.write_text(
        raw.replace("basis: DOC2-LT S.6", "comment: DOC2-LT S.6"), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="basis"):
        load_config(tmp_path)
