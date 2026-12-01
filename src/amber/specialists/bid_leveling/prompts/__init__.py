"""Versioned prompt registry and AgentSpec registration for bid_leveling (DOC3 §P.4)."""

from __future__ import annotations

from pathlib import Path

from amber.core.agent import AgentSpec, ClaimSet, PromptRegistry, register_agent_spec
from amber.core.contract.registries import RoleAlias

__all__ = [
    "BID_LEVELING_PROMPTS",
    "PROMPT_DIR",
    "register_bid_leveling_agent",
]

PROMPT_DIR = Path(__file__).resolve().parent
BID_LEVELING_PROMPTS = PromptRegistry(PROMPT_DIR)


def register_bid_leveling_agent() -> None:
    """Register per-phase AgentSpecs for bid_leveling (idempotent)."""
    free_keys = frozenset({"expr_id", "series_id"})
    phase_specs: tuple[tuple[str | None, RoleAlias, RoleAlias], ...] = (
        ("baseline", RoleAlias.STRONG, RoleAlias.STRONG),
        ("bidder", RoleAlias.STRONG, RoleAlias.MID),
        ("plug", RoleAlias.MID, RoleAlias.MID),
        ("draft", RoleAlias.MID, RoleAlias.MID),
        (None, RoleAlias.STRONG, RoleAlias.MID),
    )
    for phase_name, role, claim_role in phase_specs:
        register_agent_spec(
            "bid_leveling",
            AgentSpec(
                role=role,
                claim_role=claim_role,
                prompts=BID_LEVELING_PROMPTS,
                claim_model=ClaimSet,
                free_id_keys=free_keys,
            ),
            phase=phase_name,
        )
