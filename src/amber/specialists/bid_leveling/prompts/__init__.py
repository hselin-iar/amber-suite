"""Versioned prompt registry, local-safe schemas, and AgentSpec registration (DOC3 §P.4)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, cast

from pydantic import Field

from amber.core.agent import AgentSpec, ClaimSet, PromptRegistry, register_agent_spec
from amber.core.contract import StrictModel
from amber.core.contract.registries import RoleAlias
from amber.core.contract.tasks.bid_leveling import TERM_FIELD_MODELS, Polarity, TaxonomyCode
from amber.specialists.bid_leveling.tools import (
    AtomizeClausesArgs,
    DraftQuestionArgs,
    MapLineArgs,
    ProposeBaselineLineArgs,
    ProposePlugBasisArgs,
    RecordBidLineArgs,
    RecordBidStructureArgs,
    RecordDeliveryClaimArgs,
    RecordIdentityArgs,
    RecordTermArgs,
)

__all__ = [
    "BID_LEVELING_PROMPTS",
    "BL_LOCAL_MODELS",
    "PROMPT_DIR",
    "RecordTermLocalArgs",
    "bid_leveling_local_schemas",
    "parse_local_record_term",
    "register_bid_leveling_agent",
]

PROMPT_DIR = Path(__file__).resolve().parent
BID_LEVELING_PROMPTS = PromptRegistry(PROMPT_DIR)


class RecordTermLocalArgs(StrictModel):
    """Flat local-safe record_term schema (`fields_json` string parsed into TERM_FIELD_MODELS)."""

    bidder_id: str
    taxonomy_code: TaxonomyCode | None
    polarity: Polarity
    fields_json: str = "{}"
    clause_ids: list[str] = Field(min_length=1)
    category_tag: str | None = None
    evidence_ids: list[str] = Field(min_length=1)


def parse_local_record_term(args: RecordTermLocalArgs) -> RecordTermArgs:
    """Parse `fields_json`, validate against `TERM_FIELD_MODELS`, and lift to RecordTermArgs."""
    raw_fields: Any = json.loads(args.fields_json or "{}")
    if not isinstance(raw_fields, dict):
        raise ValueError("fields_json must decode to a JSON object")
    fields_dict = cast("dict[str, Any]", raw_fields)
    if args.taxonomy_code is not None and args.taxonomy_code in TERM_FIELD_MODELS:
        validated = TERM_FIELD_MODELS[args.taxonomy_code].model_validate(fields_dict)
        fields_dict = validated.model_dump(mode="json")
    return RecordTermArgs(
        bidder_id=args.bidder_id,
        taxonomy_code=args.taxonomy_code,
        polarity=args.polarity,
        fields=fields_dict,
        clause_ids=args.clause_ids,
        category_tag=args.category_tag,
        evidence_ids=args.evidence_ids,
    )


BL_LOCAL_MODELS: dict[str, type[StrictModel]] = {
    "bid_leveling_propose_baseline_line": ProposeBaselineLineArgs,
    "bid_leveling_record_bid_structure": RecordBidStructureArgs,
    "bid_leveling_record_identity": RecordIdentityArgs,
    "bid_leveling_record_bid_line": RecordBidLineArgs,
    "bid_leveling_atomize_clauses": AtomizeClausesArgs,
    "bid_leveling_record_term_local": RecordTermLocalArgs,
    "bid_leveling_record_delivery_claim": RecordDeliveryClaimArgs,
    "bid_leveling_map_line": MapLineArgs,
    "bid_leveling_propose_plug_basis": ProposePlugBasisArgs,
    "bid_leveling_draft_question": DraftQuestionArgs,
}


_NUMERIC_BOUNDS = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf")
_NON_MONOTONE = ("not", "if", "then", "else", "unevaluatedItems", "unevaluatedProperties")


def _inline_local_safe(node: Any, defs: dict[str, Any], stack: tuple[str, ...]) -> Any:
    if isinstance(node, list):
        return [_inline_local_safe(x, defs, stack) for x in cast("list[Any]", node)]
    if not isinstance(node, dict):
        return node

    out = copy.deepcopy(cast("dict[str, Any]", node))
    out.pop("$defs", None)
    out.pop("definitions", None)
    for k in _NON_MONOTONE:
        out.pop(k, None)

    if "$ref" in out:
        ref = str(out.pop("$ref"))
        ref_name = ref.rsplit("/", 1)[-1]
        if ref in stack:
            raise ValueError(f"recursive $ref cannot be made local-safe: {ref}")
        target = _inline_local_safe(defs[ref_name], defs, (*stack, ref))
        if out and isinstance(target, dict):
            combined: dict[str, Any] = {
                "allOf": [
                    cast("dict[str, Any]", target),
                    cast("dict[str, Any]", _inline_local_safe(out, defs, stack)),
                ]
            }
            return combined
        return target

    if "oneOf" in out:
        alts = cast("list[Any]", out.pop("oneOf"))
        out["anyOf"] = [_inline_local_safe(a, defs, stack) for a in alts]
    if "prefixItems" in out:
        out.pop("prefixItems")

    kind = out.get("type")
    is_int = kind == "integer" or (
        isinstance(kind, list) and set(cast("list[str]", kind)) <= {"integer", "null"}
    )
    if not is_int:
        for b in _NUMERIC_BOUNDS:
            out.pop(b, None)

    for key in ("anyOf", "allOf"):
        if key in out and isinstance(out[key], list):
            out[key] = [_inline_local_safe(c, defs, stack) for c in cast("list[Any]", out[key])]
    for key in ("properties", "patternProperties", "dependentSchemas"):
        if key in out and isinstance(out[key], dict):
            out[key] = {
                str(mk): _inline_local_safe(mv, defs, stack)
                for mk, mv in cast("dict[Any, Any]", out[key]).items()
            }
    for key in ("items", "additionalProperties", "contains", "propertyNames"):
        if key in out and isinstance(out[key], (dict, list)):
            out[key] = _inline_local_safe(out[key], defs, stack)
    if "anyOf" in out and "properties" in out:
        out.pop("anyOf")
    return out


def bid_leveling_local_schemas() -> dict[str, dict[str, Any]]:
    """Build local-safe JSON Schemas for every structured bid_leveling prompt/tool step."""
    schemas: dict[str, dict[str, Any]] = {}
    for name, model in BL_LOCAL_MODELS.items():
        raw = model.model_json_schema()
        defs = dict(cast("dict[str, Any]", raw.get("$defs") or {}))
        schemas[name] = cast("dict[str, Any]", _inline_local_safe(raw, defs, ()))
    return schemas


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
