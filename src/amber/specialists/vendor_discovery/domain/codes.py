"""Resolve typed discovery needs against the configured code maps."""

from dataclasses import dataclass

from amber.core.contract.shared_types import EquipmentClass
from amber.core.contract.tasks.vendor_discovery import Need, TradeCode
from amber.specialists.vendor_discovery.config import CodeMaps


@dataclass(frozen=True)
class NeedResolution:
    equipment_class: EquipmentClass | None = None
    trade_code: TradeCode | None = None
    ambiguous: bool = True


def map_need(need: Need, maps: CodeMaps) -> NeedResolution:
    section = need.spec_section or ""
    if need.kind == "TRADE":
        for trade, row in maps.trades.items():
            explicit_match = trade == need.trade_code
            inferred_match = need.trade_code is None and row.division == section[:2]
            if explicit_match or inferred_match:
                return NeedResolution(trade_code=trade, ambiguous=row.status != "sourced")
        return NeedResolution()

    equipment = need.equipment_class
    section_row = maps.sections.get(section)
    if section_row is None:
        for prefix in sorted(maps.sections, key=len, reverse=True):
            if section.startswith(prefix + " ") or section.startswith(prefix + "."):
                section_row = maps.sections[prefix]
                break
    if equipment is None or equipment == "other":
        if section_row is None:
            return NeedResolution()
        equipment = section_row.equipment_class
    row = maps.equipment.get(equipment)
    return NeedResolution(
        equipment_class=equipment,
        ambiguous=row is None or row.status != "sourced",
    )
