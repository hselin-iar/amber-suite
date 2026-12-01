"""Step 2 tests: BlConfig loader, missing-basis rejection, YAML packs, and IDs."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from amber.core.contract.tasks.bid_leveling import SUBJECT_FAMILY, BlFindingType, TaxonomyCode
from amber.specialists.bid_leveling import ids as bl_ids
from amber.specialists.bid_leveling.config import config_hash, load_bl_config

ROOT = Path(__file__).resolve().parents[3]


def test_load_bl_config_and_hash_stable() -> None:
    cfg1 = load_bl_config(ROOT / "config")
    cfg2 = load_bl_config(ROOT / "config")
    assert cfg1 == cfg2
    assert cfg1.config_hash == config_hash(
        ROOT / "config" / "rulepacks" / "bid_leveling.yaml",
        ROOT / "config" / "bid_leveling" / "taxonomy.yaml",
        ROOT / "config" / "bid_leveling" / "synonyms.yaml",
        ROOT / "config" / "bid_leveling" / "index_aliases.yaml",
        ROOT / "config" / "bid_leveling" / "class_defaults.yaml",
        ROOT / "config" / "bid_leveling" / "clarify_templates.yaml",
    )
    assert len(cfg1.taxonomy) == 26
    assert "generator_diesel" in cfg1.class_defaults
    assert sum(w.weight for w in cfg1.class_defaults["generator_diesel"].basket) == Decimal("1.0")
    assert cfg1.plug_bands["unknown"] == cfg1.plug_bands["class_3"]


def test_loader_rejects_missing_basis(tmp_path: Path) -> None:
    # Copy config tree into tmp_path and drop one `basis` field
    for rel in (
        "rulepacks/bid_leveling.yaml",
        "bid_leveling/taxonomy.yaml",
        "bid_leveling/synonyms.yaml",
        "bid_leveling/index_aliases.yaml",
        "bid_leveling/class_defaults.yaml",
        "bid_leveling/clarify_templates.yaml",
    ):
        src = ROOT / "config" / rel
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

    rp_path = tmp_path / "rulepacks" / "bid_leveling.yaml"
    data = yaml.safe_load(rp_path.read_text(encoding="utf-8"))
    del data["arith_tol_pct"]["basis"]
    rp_path.write_text(yaml.safe_dump(data), encoding="utf-8")

    with pytest.raises(ValueError, match="basis"):
        load_bl_config(tmp_path)


def test_ids_deterministic_and_subject_ids_for_all_types() -> None:
    from typing import get_args

    bl_id = bl_ids.baseline_line_id("SYN-DC1", "26 32 15", "Furnish 2000 kW generator")
    assert bl_id == bl_ids.baseline_line_id(
        "SYN-DC1", "26 32 15", "  furnish   2000 kw  generator "
    )
    cid = bl_ids.clause_id("LIN-1", {"page": 2}, "text-hash-1")
    assert cid.startswith("cl-")
    cmp_id = bl_ids.computation_id("compute_leveled_range", "1.0", {"base": "100"})
    assert cmp_id.startswith("cmp-")

    # Every BlFindingType maps through SUBJECT_FAMILY and subject_ids_for
    sample_payloads: dict[str, dict[str, object]] = {
        "baseline_line": {"package_id": "P", "baseline_line_id": "L1"},
        "baseline_conflict": {"package_id": "P", "baseline_line_ids": ["L2", "L1"]},
        "document_currency": {"package_id": "P", "bidder_id": "B1"},
        "bid_intake": {"package_id": "P", "bidder_id": "B1"},
        "line_mapping": {"package_id": "P", "bidder_id": "B1", "baseline_line_id": "L1"},
        "exclusion": {"package_id": "P", "bidder_id": "B1", "clause_id": "C1"},
        "condition": {"package_id": "P", "bidder_id": "B1", "clause_id": "C1"},
        "qualification": {"package_id": "P", "bidder_id": "B1", "clause_id": "C1"},
        "delivery_claim": {"package_id": "P", "bidder_id": "B1", "item_id": "I1"},
        "entity_unresolved": {"package_id": "P", "bidder_id": "B1"},
        "arithmetic_conflict": {"package_id": "P", "bidder_id": "B1", "variant": "total_vs_lines"},
        "adjustment": {"package_id": "P", "bidder_id": "B1", "baseline_line_id": "L1"},
        "leveled_range": {"package_id": "P", "bidder_id": "B1"},
        "commercial_risk": {"package_id": "P", "bidder_id": "B1", "c_code": "C-ESC"},
        "validity_countdown": {"package_id": "P", "bidder_id": "B1"},
        "price_screen": {
            "package_id": "P",
            "bidder_id": "B1",
            "screen_id": "PS-WB-ABS",
            "baseline_line_id": None,
        },
        "possible_material_deviation": {
            "package_id": "P",
            "bidder_id": "B1",
            "category": "X-OFL:crane_lift",
        },
        "ordering_statement": {"package_id": "P", "item_id": "I1"},
        "injection_text": {
            "package_id": "P",
            "bidder_id": "B1",
            "document_id": "D1",
            "locator": {"page": 1},
        },
        "clarification_draft": {"package_id": "P", "bidder_id": "B1", "issue_subject_key": "SK-1"},
    }
    assert set(sample_payloads) == set(get_args(BlFindingType))
    for ftype, payload in sample_payloads.items():
        sids = bl_ids.subject_ids_for(ftype, payload)
        sk = bl_ids.subject_key(SUBJECT_FAMILY[ftype], sids)
        assert sk.startswith("SK-")

    # All 26 taxonomy codes exist in ids constants
    assert set(bl_ids.TAXONOMY_CODES) == set(get_args(TaxonomyCode))
