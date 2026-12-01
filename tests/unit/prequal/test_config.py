from decimal import Decimal
from pathlib import Path

import pytest

from amber.specialists.prequal.config import load_config, validate_overrides

ROOT = Path(__file__).resolve().parents[3] / "config"


def test_policy_requires_basis_and_keeps_unset_values(tmp_path: Path) -> None:
    cfg = load_config(ROOT, "prequal_default_us")
    assert cfg.profile["insurance.umbrella_usd"].value is None
    assert cfg.profile["insurance.umbrella_usd"].basis == "no_public_default"
    assert validate_overrides(cfg.profile, {"insurance.umbrella_usd": Decimal(10)}) == {
        "insurance.umbrella_usd": Decimal(10),
    }
    with pytest.raises(ValueError, match="Unknown policy"):
        validate_overrides(cfg.profile, {"not_a_policy_key": 1})
    for name in cfg.file_hashes:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / name).read_bytes())
    profile = tmp_path / "prequal/policy_profiles/prequal_default_us.yaml"
    text = profile.read_text(encoding="utf-8")
    profile.write_text(text.replace("basis: no_public_default", "comment: no_public_default"))
    with pytest.raises(ValueError, match="basis"):
        load_config(tmp_path, "prequal_default_us")
