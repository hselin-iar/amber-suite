"""Config loader (DOC3-RC §P.13 row 2; §P.11 `config.py`)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from amber.core.specialist import RulePackView
from amber.specialists.reviewer import ids
from amber.specialists.reviewer.config import CONFIG_ROOT, ReviewerConfig


def _copy(tmp_path: Path) -> Path:
    root = tmp_path / "config"
    shutil.copytree(CONFIG_ROOT / "reviewer", root / "reviewer")
    (root / "rulepacks").mkdir()
    shutil.copy(CONFIG_ROOT / "rulepacks" / "reviewer.yaml", root / "rulepacks" / "reviewer.yaml")
    return root


def test_loads_and_versions_agree() -> None:
    cfg = ReviewerConfig.load()
    assert cfg.rulepack_version == ids.RULE_PACK_VERSION
    assert cfg.rubric.version == cfg.settings["rubric.current"]
    assert {r.row_id for r in cfg.registry.rows} == {f"CC-0{n}" for n in range(1, 10)}


def test_from_views_matches_file_load() -> None:
    view = RulePackView.load(CONFIG_ROOT / "rulepacks" / "reviewer.yaml")
    a, b = ReviewerConfig.from_views(view), ReviewerConfig.load()
    assert dict(a.settings) == dict(b.settings)
    assert a.rubric.sha256 == b.rubric.sha256


def test_from_views_loads_once_and_reloads_on_edit(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    view = RulePackView.load(root / "rulepacks" / "reviewer.yaml")
    first = ReviewerConfig.from_views(view, root)
    assert ReviewerConfig.from_views(view, root) is first
    path = root / ids.CONSISTENCY_REGISTRY_PATH
    path.write_text(path.read_text() + "\n# edited\n")
    again = ReviewerConfig.from_views(view, root)
    assert again is not first
    assert (
        again.file_hashes[ids.CONSISTENCY_REGISTRY_PATH]
        != first.file_hashes[ids.CONSISTENCY_REGISTRY_PATH]
    )


def test_loader_rejects_a_rulepack_key_without_basis(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    path = root / "rulepacks" / "reviewer.yaml"
    data = yaml.safe_load(path.read_text())
    del data["settings"]["page_window"]["basis"]
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="page_window"):
        ReviewerConfig.load(root)


def test_loader_rejects_an_empty_basis(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    path = root / "rulepacks" / "reviewer.yaml"
    data = yaml.safe_load(path.read_text())
    data["settings"]["name.strong"]["basis"] = "  "
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match=r"name\.strong"):
        ReviewerConfig.load(root)


@pytest.mark.parametrize(
    "rel",
    [
        ids.CONSISTENCY_REGISTRY_PATH,
        ids.CHECK_KIND_DEFAULTS_PATH,
        ids.READ_FIELDS_PATH,
        ids.INJECTION_PATTERNS_PATH,
        ids.ATOMIZE_TEMPLATES_PATH,
        "reviewer/rubric/rc-rubric-0.3.yaml",
    ],
)
def test_loader_rejects_a_reviewer_file_without_basis(tmp_path: Path, rel: str) -> None:
    root = _copy(tmp_path)
    data = yaml.safe_load((root / rel).read_text())
    del data["basis"]
    (root / rel).write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="basis"):
        ReviewerConfig.load(root)


def test_rubric_hash_recorded_as_config_dependency() -> None:
    cfg = ReviewerConfig.load()
    deps = {d.ref_id: d for d in cfg.config_deps()}
    rubric = deps["config/reviewer/rubric/rc-rubric-0.3.yaml"]
    assert rubric.kind == "config"
    assert rubric.content_hash == cfg.rubric.sha256 != ""
    assert rubric.version == "rc-rubric-0.3"
    expected = {
        "config/rulepacks/reviewer.yaml",
        f"config/{ids.CONSISTENCY_REGISTRY_PATH}",
        f"config/{ids.CHECK_KIND_DEFAULTS_PATH}",
        f"config/{ids.READ_FIELDS_PATH}",
        f"config/{ids.INJECTION_PATTERNS_PATH}",
        f"config/{ids.ATOMIZE_TEMPLATES_PATH}",
    }
    assert expected <= set(deps)


def test_rubric_edit_changes_its_hash(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    rel = root / "reviewer" / "rubric" / "rc-rubric-0.3.yaml"
    rel.write_text(rel.read_text().replace("claimed value", "claimed number"))
    assert ReviewerConfig.load(root).rubric.sha256 != ReviewerConfig.load().rubric.sha256


def test_parallel_units_falls_back_to_the_core_default_when_the_key_is_missing() -> None:
    from amber.specialists.reviewer.specialist import parallel_units

    assert parallel_units({"parallel.units": 4}) == 4
    assert parallel_units({}) is None  # BaseSpecialist default: the profile's limit alone
