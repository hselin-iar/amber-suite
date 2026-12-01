"""Jurisdiction-driven severity and material deviation logic (BL-4, BL-14, DOC2 §S.4)."""

from __future__ import annotations

from collections.abc import Mapping

from amber.core.contract import Severity
from amber.core.contract.tasks.bid_leveling import ProcurementMode, TaxonomyCode

__all__ = ["severity_for"]


def severity_for(
    code: TaxonomyCode,
    mode: ProcurementMode,
    ctx_flags: Mapping[str, bool],
) -> tuple[Severity, bool]:
    """Return (severity, possible_material_deviation) for a taxonomy code and procurement mode."""
    if code == "C-TERMS":
        return "blocking", True
    if code == "C-ESC":
        if mode == "federal_sealed":
            return "blocking", True
        return "review", False
    if code == "C-VAL":
        return ("blocking", False) if ctx_flags.get("expired_at_award") else ("review", False)
    if code == "C-LD":
        if mode == "federal_sealed" or ctx_flags.get("rfq_requires_lds"):
            return "blocking", True
        return "review", False
    if code in ("Q-ADD",):
        return "blocking", False
    if code in ("Q-DEV",) and mode == "federal_sealed":
        return "blocking", True
    if code.startswith("X-"):
        if mode == "federal_sealed" and code not in (
            "X-STO",
            "X-WAR",
            "X-TAX",
            "X-FUEL",
            "X-TRN",
            "X-SPR",
        ):
            return "blocking", True
        if ctx_flags.get("bl4_material"):
            return "blocking", True
        return "review", False
    return "review", False
