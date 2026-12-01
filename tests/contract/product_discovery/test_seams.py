from amber.core.contract.tasks.product_discovery import (
    FindAlternativesTask,
    PdHo3Task,
    PdHo4Task,
    ResolveProductTask,
)
from amber.core.contract.tasks.vendor_discovery import FindVendorsTask, ResolveEntityTask


def test_sc_ho_2_plan_fills_constraints_later() -> None:
    task = FindAlternativesTask.model_validate(
        {
            "item_id": "SYN-ITEM",
            "equipment_class": "generator_diesel",
            "requirement_set_id": "SYN-REQSET",
            "reason": "DEVIATION_FOUND",
            "unmet_requirement_ids": ["SYN-REQ"],
            "origin_finding_ids": ["F-SYN"],
        }
    )
    assert task.constraints is None


def test_lt_ho_3_preserves_equipment_and_normalizes_rating_and_section() -> None:
    task = ResolveProductTask.model_validate(
        {
            "equipment_class": "generator_diesel",
            "spec_section": "263213",
            "rating": {"value": "2000", "unit_ucum": "kVA"},
            "mentions": [{"mention_id": "SYN-ITEM", "source_ref": {"finding_id": "F-SYN"}}],
        }
    )
    assert task.spec_section == "26 32 13"
    assert task.rating is not None
    assert task.rating.unit_ucum == "kV.A"


def test_vendor_discovery_receivers_accept_the_mirrors() -> None:
    resolve = PdHo3Task.model_validate(
        {
            "records": [
                {
                    "record_ref": "MK-SYN",
                    "surface_name": "Synthetic Maker",
                    "source_ref": {"url": "syn://fixture/page"},
                }
            ],
        }
    )
    ResolveEntityTask.model_validate(resolve.model_dump(exclude_none=True))
    find = PdHo4Task.model_validate(
        {
            "need": {
                "equipment_class": "generator_diesel",
                "product_id": "SYN-PRODUCT",
                "scope_summary": "Diesel generator",
            },
            "region": {"anchor": {"country": "US", "postal_code": "23220"}},
        }
    )
    FindVendorsTask.model_validate(find.model_dump(exclude_none=True))
