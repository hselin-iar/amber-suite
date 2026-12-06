"""Versioned prompt registry, local-safe schemas, and AgentSpec registration (DOC3 §P.4)."""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

from pydantic import Field

from amber.core.agent import AgentSpec, ClaimSet, PromptRegistry, register_agent_spec
from amber.core.contract import StrictModel
from amber.core.contract.registries import RoleAlias
from amber.core.contract.tasks.bid_leveling import TERM_FIELD_MODELS, Polarity, TaxonomyCode
from amber.core.llm import to_local_safe
from amber.specialists.bid_leveling.tools import (
    AtomizeClausesArgs,
    DraftQuestionArgs,
    MapLineArgs,
    ProposeBaselineLineArgs,
    ProposePlugBasisArgs,
    RecordAddendaArgs,
    RecordBaselineConflictArgs,
    RecordBidLineArgs,
    RecordBidStructureArgs,
    RecordDeliveryClaimArgs,
    RecordIdentityArgs,
    RecordSupersessionArgs,
    RecordTermArgs,
)

__all__ = [
    "BID_LEVELING_PROMPTS",
    "BL_LOCAL_MODELS",
    "LOCAL_SCHEMA_DIR",
    "PROMPT_DIR",
    "RecordTermLocalArgs",
    "bid_leveling_local_schemas",
    "parse_local_record_term",
    "register_bid_leveling_agent",
    "write_local_schemas",
]

PROMPT_DIR = Path(__file__).resolve().parent
LOCAL_SCHEMA_DIR = Path(__file__).resolve().parents[5] / "schemas" / "local"
BID_LEVELING_PROMPTS = PromptRegistry(PROMPT_DIR)


class RecordTermLocalArgs(StrictModel):
    """Flat local-safe record_term schema (`fields_json` string parsed into TERM_FIELD_MODELS)."""

    bidder_id: str
    taxonomy_code: TaxonomyCode | None
    polarity: Polarity
    fields_json: str = "{}"
    clause_ids: list[str] = Field(min_length=1)
    agreement: str = "1.0"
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
    agreement_val = Decimal(args.agreement)
    if not Decimal("0") <= agreement_val <= Decimal("1"):
        raise ValueError("agreement must be between 0 and 1")
    return RecordTermArgs(
        bidder_id=args.bidder_id,
        taxonomy_code=args.taxonomy_code,
        polarity=args.polarity,
        fields=fields_dict,
        clause_ids=args.clause_ids,
        agreement=agreement_val,
        category_tag=args.category_tag,
        evidence_ids=args.evidence_ids,
    )


BL_LOCAL_MODELS: dict[str, type[StrictModel]] = {
    "bid_leveling_propose_baseline_line": ProposeBaselineLineArgs,
    "bid_leveling_record_baseline_conflict": RecordBaselineConflictArgs,
    "bid_leveling_record_supersession": RecordSupersessionArgs,
    "bid_leveling_record_acknowledged_addenda": RecordAddendaArgs,
    "bid_leveling_record_bid_structure": RecordBidStructureArgs,
    "bid_leveling_record_bidder_identity": RecordIdentityArgs,
    "bid_leveling_record_bid_line": RecordBidLineArgs,
    "bid_leveling_atomize_clauses": AtomizeClausesArgs,
    "bid_leveling_record_term_local": RecordTermLocalArgs,
    "bid_leveling_record_delivery_claim": RecordDeliveryClaimArgs,
    "bid_leveling_map_line": MapLineArgs,
    "bid_leveling_propose_plug_basis": ProposePlugBasisArgs,
    "bid_leveling_draft_question": DraftQuestionArgs,
}


def bid_leveling_local_schemas() -> dict[str, dict[str, Any]]:
    """Build local-safe JSON Schemas via `core.llm.to_local_safe` for bid_leveling tools."""
    return {
        name: to_local_safe(model.model_json_schema()) for name, model in BL_LOCAL_MODELS.items()
    }


def write_local_schemas(out_dir: Path = LOCAL_SCHEMA_DIR, *, check: bool = False) -> list[Path]:
    """Write (or with `check=True`, return stale) committed `schemas/local/bid_leveling_*.json`."""
    stale: list[Path] = []
    for name, schema in sorted(bid_leveling_local_schemas().items()):
        path = out_dir / f"{name}.json"
        text = json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        if path.exists() and path.read_text(encoding="utf-8") == text:
            continue
        stale.append(path)
        if not check:
            out_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    return stale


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


if __name__ == "__main__":  # pragma: no cover
    changed = write_local_schemas(check="--check" in sys.argv)
    for p in changed:
        print(p)
    sys.exit(1 if changed and "--check" in sys.argv else 0)
