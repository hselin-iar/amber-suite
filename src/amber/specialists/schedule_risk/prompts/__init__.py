"""Versioned prompt registry, local-safe claim schemas, and AgentSpec registration (DOC3 §P.4)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from pydantic import Field

from amber.core.agent import AgentSpec, ClaimSet, PromptRegistry, register_agent_spec
from amber.core.contract.base import StrictModel
from amber.core.contract.registries import RoleAlias
from amber.core.contract.tasks.schedule_risk import ChainStage, LinkBasis

__all__ = [
    "SCHEDULE_RISK_PROMPTS",
    "ClaimedActual",
    "LinkClaim",
    "ProjectChoice",
    "register_schedule_risk_agent",
    "schedule_risk_link_schema",
]

PROMPT_DIR = Path(__file__).resolve().parent
SCHEDULE_RISK_PROMPTS = PromptRegistry(PROMPT_DIR)


class LinkClaim(StrictModel):
    """Flat, local-safe claim model for step-B formatting in sr_format_link."""

    item_id: str
    activity_ref: str
    chain_stage: ChainStage
    link_basis: LinkBasis
    evidence_ids: list[str] = Field(min_length=1)
    rationale: str = Field(max_length=300)


class ProjectChoice(StrictModel):
    selector: str | None = None
    finish_ref: str
    evidence_ids: list[str] = Field(min_length=1)


class ClaimedActual(StrictModel):
    event: str
    date: str
    evidence_id: str


def _inline_defs(node: Any, defs: dict[str, Any]) -> Any:
    if isinstance(node, dict):
        node_map = cast(dict[Any, Any], node)
        if "$ref" in node_map:
            ref_name = str(node_map["$ref"]).rsplit("/", 1)[-1]
            return _inline_defs(dict(defs.get(ref_name, {})), defs)
        return {str(k): _inline_defs(v, defs) for k, v in node_map.items() if k != "$defs"}
    if isinstance(node, list):
        return [_inline_defs(x, defs) for x in cast(list[Any], node)]
    return node


def schedule_risk_link_schema() -> dict[str, Any]:
    """Generate the flat local-safe JSON Schema for LinkClaim."""
    raw = LinkClaim.model_json_schema()
    defs = dict(raw.get("$defs") or {})
    return dict(_inline_defs(raw, defs))


def register_schedule_risk_agent() -> None:
    """Register the AgentSpec for schedule_delivery_risk across agentic phases."""
    spec_link = AgentSpec(
        role=RoleAlias.MID,
        claim_role=RoleAlias.SMALL,
        prompts=SCHEDULE_RISK_PROMPTS,
        claim_model=ClaimSet,
        free_id_keys=frozenset({"expr_id", "schedule_id", "cpm_run_ref"}),
    )
    register_agent_spec("schedule_delivery_risk", spec_link)
