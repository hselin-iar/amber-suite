from __future__ import annotations

import base64
import hashlib
import json
from decimal import Decimal
from typing import Any

from amber.core.contract.tasks.compliance import Verdict
from amber.specialists.compliance.domain.ids import pair_key
from amber.specialists.compliance.domain.operators import compare
from amber.specialists.compliance.domain.units import QuantityKindMismatch, normalize
from amber.specialists.compliance.models import (
    ClaimRecord,
    Comparison,
    DeclarationDraft,
    RequirementRecord,
    RuleEffect,
    VerdictResult,
)

_TERMINAL_DOWNGRADES = {"cannot_assess", "missing_evidence"}


def is_downgrade(original: Verdict, candidate: Verdict) -> bool:
    return candidate == original or (
        original not in _TERMINAL_DOWNGRADES and candidate in _TERMINAL_DOWNGRADES
    )


def validate_effect(
    effect: RuleEffect,
    original: dict[str, Verdict],
    original_severities: dict[str, str] | None = None,
) -> None:
    for pair, candidate in effect.verdict_overrides.items():
        if pair not in original:
            raise ValueError(f"rule {effect.rule_id} overrides an unknown pair {pair!r}")
        if not is_downgrade(original[pair], candidate):
            raise ValueError(
                f"rule {effect.rule_id} may not raise verdict {original[pair]!r} to {candidate!r}"
            )
    if original_severities is not None:
        severity_rank = {"info": 0, "review": 1, "blocking": 2}
        for finding_id, candidate in effect.severity_overrides.items():
            if finding_id not in original_severities:
                raise ValueError(
                    f"rule {effect.rule_id} overrides an unknown finding {finding_id!r}"
                )
            current = original_severities[finding_id]
            if current not in severity_rank or candidate not in severity_rank:
                raise ValueError("unknown severity")
            if severity_rank[candidate] < severity_rank[current]:
                raise ValueError(
                    f"rule {effect.rule_id} may not lower severity {current!r} to {candidate!r}"
                )


def compute_pair(
    req: RequirementRecord,
    claims: list[ClaimRecord],
    decls: list[DeclarationDraft],
    dictionary: Any,
    cfg: dict[str, Any],
) -> VerdictResult | None:
    offered = cfg.get("offered_key")
    if not isinstance(offered, str) or not offered:
        raise ValueError("cfg.offered_key is required to compute a compliance pair")
    key = pair_key(req.requirement_id, offered)
    if req.status in ("deleted_by_addendum", "superseded_by_addendum"):
        return None
    if (
        req.status in ("ambiguous", "conflict")
        or req.draft.parameter == "unmapped"
        or req.draft.operator == "text_judgment"
    ):
        return _result(
            key, req, "cannot_assess", None, "requirement is not mechanically assessable"
        )
    admissible = [
        claim
        for claim in claims
        if claim.admissible and claim.draft.parameter == req.draft.parameter
    ]
    if not admissible:
        return _result(key, req, "missing_evidence", None, "no admissible claim")
    if any(claim.draft.qualifier != "typical" for claim in admissible):
        admissible = [claim for claim in admissible if claim.draft.qualifier != "typical"]
    outcomes = [_single_claim_outcome(req, claim, dictionary, cfg) for claim in admissible]
    newest_revision_claim_ids = cfg.get("newest_revision_claim_ids")
    if newest_revision_claim_ids is not None:
        outcomes = _drop_older_revisions(outcomes, set(newest_revision_claim_ids))
    kinds = {kind for kind, _, _ in outcomes}
    if len(kinds) > 1:
        return _result(key, req, "conflicting_evidence", None, "admissible claims conflict")
    best = min(outcomes, key=lambda outcome: outcome[1].evidence_rank)
    kind, claim, comparison = best
    if kind == "undecidable":
        return _result(key, req, "cannot_assess", claim, comparison.reason, comparison)
    if kind == "satisfies":
        return _result(key, req, "compliant", claim, comparison.reason, comparison)
    declaration = _map_declaration(req, decls)
    verdict: Verdict = "deviation_declared" if declaration else "deviation_undisclosed"
    return _result(
        key,
        req,
        verdict,
        claim,
        comparison.reason,
        comparison,
        declaration.evidence_id if declaration else None,
    )


def compute_all(
    requirements: list[RequirementRecord],
    claims: list[ClaimRecord],
    declarations: list[DeclarationDraft],
    dictionary_by_parameter: dict[str, Any],
    cfg: dict[str, Any],
) -> list[VerdictResult]:
    results: list[VerdictResult] = []
    for requirement in requirements:
        requirement_cfg = dict(cfg)
        requirement_cfg["offered_key"] = cfg["offered_key"]
        result = compute_pair(
            requirement,
            claims,
            declarations,
            dictionary_by_parameter.get(requirement.draft.parameter),
            requirement_cfg,
        )
        if result is not None:
            results.append(result)
    return results


def _single_claim_outcome(
    req: RequirementRecord, claim: ClaimRecord, dictionary: Any, cfg: dict[str, Any]
) -> tuple[str, ClaimRecord, Comparison]:
    del cfg
    if dictionary is None:
        return "undecidable", claim, _comparison("parameter is not mapped")
    required_keys = set(dictionary.condition_keys)
    required_condition = req.draft.condition.model_dump()
    offered_condition = claim.draft.condition.model_dump()
    condition_mismatch = False
    for key in required_keys:
        optional = key.endswith("?")
        field = key.removesuffix("?")
        offered_value = offered_condition.get(field)
        if offered_value is None:
            if not optional:
                condition_mismatch = True
                break
        elif offered_value != required_condition.get(field):
            condition_mismatch = True
            break
    if condition_mismatch:
        return "undecidable", claim, _comparison("SC-11: condition mismatch")
    required = req.draft.value
    offered = claim.draft.value
    try:
        if bool(req.draft.unit) != bool(claim.draft.unit):
            return "undecidable", claim, _comparison("one side has no unit")
        if (
            req.draft.unit
            and claim.draft.unit
            and isinstance(required, Decimal)
            and isinstance(offered, Decimal)
        ):
            required = normalize(
                required,
                req.draft.unit,
                dictionary.canonical_unit or req.draft.unit,
                dictionary.quantity_kind,
            )
            offered = normalize(
                offered,
                claim.draft.unit,
                dictionary.canonical_unit or claim.draft.unit,
                dictionary.quantity_kind,
            )
        result = compare(
            req.draft.operator,
            required,
            offered,
            qty_kind=dictionary.quantity_kind,
            better=dictionary.better_direction,
            abs_tol=Decimal(dictionary.abs_tol),
            offered_is_range=isinstance(offered, list)
            and all(isinstance(value, Decimal) for value in offered),
        )
    except QuantityKindMismatch:
        return "undecidable", claim, _comparison("SC-3: quantity kind mismatch")
    if result.satisfied is None:
        return "undecidable", claim, result
    return ("satisfies" if result.satisfied else "differs"), claim, result


def _drop_older_revisions(
    outcomes: list[tuple[str, ClaimRecord, Comparison]],
    newest_revision_claim_ids: set[str],
) -> list[tuple[str, ClaimRecord, Comparison]]:
    if not newest_revision_claim_ids:
        raise ValueError("newest revision claim IDs cannot be empty")
    retained = [outcome for outcome in outcomes if outcome[1].claim_id in newest_revision_claim_ids]
    if not retained:
        raise ValueError("newest revision claim IDs do not identify a current claim")
    return retained


def _map_declaration(
    req: RequirementRecord, declarations: list[DeclarationDraft]
) -> DeclarationDraft | None:
    for declaration in declarations:
        if req.requirement_id in declaration.requirement_ids and declaration.mapping_basis in (
            "explicit_article_ref",
            "parameter_named",
        ):
            return declaration
    return None


def _result(
    key: str,
    req: RequirementRecord,
    verdict: Verdict,
    claim: ClaimRecord | None,
    reason: str,
    comparison: Comparison | None = None,
    declared_ref: str | None = None,
) -> VerdictResult:
    return VerdictResult(
        pair_key=key,
        requirement_id=req.requirement_id,
        verdict=verdict,
        governing_claim_id=claim.claim_id if claim else None,
        other_claim_ids=[],
        comparison=comparison,
        declared_ref=declared_ref,
        depends_on_judgment=bool(declared_ref),
        fired_rules=[],
    )


def _comparison(reason: str) -> Comparison:
    return Comparison(
        computation_id=_computation_id(reason),
        satisfied=None,
        margin=None,
        normalized_required=None,
        normalized_offered=None,
        reason=reason,
    )


def _computation_id(reason: str) -> str:
    encoded = json.dumps(reason, sort_keys=True, separators=(",", ":")).encode()
    digest = base64.b32encode(hashlib.sha256(encoded).digest()).decode().lower()[:26]
    return f"cmp-{digest}"
