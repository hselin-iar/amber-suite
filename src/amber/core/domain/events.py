"""Milestone vocabulary and ordering, re-exported from the contract (lead_time D-2).

The order is defined once in `amber.core.contract.shared_types`; nothing here redefines it.
"""

from __future__ import annotations

from amber.core.contract.shared_types import EVENT_ORDER, MilestoneEvent, pair_is_ordered

__all__ = ["EVENT_ORDER", "MilestoneEvent", "pair_is_ordered"]
