from itertools import combinations
from typing import Any, cast

from amber.specialists.compliance.domain.extraction import rank_is_admissible
from amber.specialists.compliance.domain.identity import compare as compare_identity
from amber.specialists.compliance.models import (
    CheckRun,
    ClaimRecord,
    FindingDraft,
    Identity,
    RuleContext,
    RuleEffect,
    RunState,
)
from amber.specialists.compliance.rules.ids import SC_6, SC_12


def apply_identity(state: RunState, ctx: RuleContext) -> RuleEffect:
    identity_config = ctx.rulepack.get("identity")
    ratio_config = (
        cast(dict[str, Any], identity_config).get("ratio_min")
        if isinstance(identity_config, dict)
        else None
    )
    ratio_min = (
        cast(dict[str, Any], ratio_config).get("value") if isinstance(ratio_config, dict) else None
    )
    if isinstance(ratio_min, bool) or not isinstance(ratio_min, int):
        raise ValueError("identity.ratio_min.value must be configured as an integer")
    if not 0 <= ratio_min <= 100:
        raise ValueError("identity.ratio_min.value must be between 0 and 100")

    claims_by_document: dict[str, list[ClaimRecord]] = {}
    for claim in sorted(
        state.claims.values(),
        key=lambda item: (item.draft.document_id, item.claim_id),
    ):
        claims_by_document.setdefault(claim.draft.document_id, []).append(claim)

    identity_by_document: dict[str, tuple[Identity, list[ClaimRecord]]] = {}
    for document_id, claims in claims_by_document.items():
        identities: list[Identity] = []
        for claim in claims:
            if claim.draft.identity not in identities:
                identities.append(claim.draft.identity)
        if len(identities) > 1:
            # SC-12 handles variant columns and multiple claims within one document.
            # J6 only compares a pinned identity across separate documents.
            continue
        identity_by_document[document_id] = (identities[0], claims)

    product_ref = state.task.get("product_ref")
    raw_anchor = (
        cast(dict[str, Any], product_ref).get("document_id")
        if isinstance(product_ref, dict)
        else getattr(product_ref, "document_id", None)
    )
    anchor_document_id = str(raw_anchor) if raw_anchor is not None else None
    document_ids = sorted(identity_by_document)
    pairs: list[tuple[str, str]] = (
        [
            (anchor_document_id, document_id)
            for document_id in document_ids
            if document_id != anchor_document_id
        ]
        if anchor_document_id is not None and anchor_document_id in identity_by_document
        else list(combinations(document_ids, 2))
    )

    findings: list[FindingDraft] = []
    for left_id, right_id in pairs:
        left_identity, _left_claims = identity_by_document[left_id]
        right_identity, _right_claims = identity_by_document[right_id]
        result = compare_identity(left_identity, right_identity, ratio_min=ratio_min)
        if result.result != "different":
            continue
        if result.field is None or result.similarity is None:
            raise ValueError("identity mismatch is missing comparison details")
        ordered_ids = sorted((left_id, right_id))
        ordered_identities = [
            identity_by_document[document_id][0].model_dump(mode="json")
            for document_id in ordered_ids
        ]
        findings.append(
            FindingDraft(
                type="document_identity_mismatch",
                payload={
                    "document_ids": ordered_ids,
                    "identities": ordered_identities,
                    "field_differing": result.field,
                    "similarity": result.similarity,
                },
                severity="blocking",
                evidence_ids=sorted(
                    {
                        claim.draft.evidence_id
                        for document_id in ordered_ids
                        for claim in identity_by_document[document_id][1]
                    }
                ),
                statement_template_id="document_identity_mismatch",
            )
        )

    return RuleEffect(rule_id="J6", finding_drafts=findings)


def claim_is_admissible(claim: ClaimRecord) -> tuple[bool, str | None]:
    if claim.draft.is_assertion_only:
        return False, "assertion-only text has no measured value"
    if not rank_is_admissible(claim.evidence_rank):
        return False, "evidence rank is not admissible"
    if claim.draft.document_type == "nrtl_listing" and not claim.draft.identity.model:
        return False, "listing does not identify the offered model"
    return claim.admissible, claim.inadmissible_reason


def apply_sc6(state: RunState, ctx: RuleContext) -> RuleEffect:
    del ctx
    claims = list(state.claims.values())
    rejected = [claim.claim_id for claim in claims if not claim_is_admissible(claim)[0]]
    return RuleEffect(
        rule_id=SC_6,
        checks=[
            CheckRun(
                check_id=SC_6,
                result="fail" if rejected else "pass",
                location=",".join(rejected) if rejected else None,
                message="Claims without admissible evidence are withheld.",
            )
        ],
    )


def apply_sc12(state: RunState, ctx: RuleContext) -> RuleEffect:
    del ctx
    claims = list(state.claims.values())
    unpinned = [claim.claim_id for claim in claims if not claim.draft.identity.model]
    return RuleEffect(
        rule_id=SC_12,
        checks=[
            CheckRun(
                check_id=SC_12,
                result="fail" if unpinned else "pass",
                location=",".join(unpinned) if unpinned else None,
                message="Claims without a pinned product identity need review.",
            )
        ],
    )
