"""`review_cache_key` (§P.5 RC-14): sha256 over canonical JSON of every input that makes a review
a different request — pure."""

from __future__ import annotations

import hashlib

from amber.core.contract.ids import canonical_json

__all__ = ["review_cache_key"]


def review_cache_key(
    *,
    target_output_hash: str,
    check_kind: str,
    rubric_sha256: str,
    rule_pack_hash: str,
    prompt_version: str,
    reviewer_model_id: str,
    checker: str | None,
    order: str,
    trial_policy: str,
) -> str:
    """`checker` is `checker_id+weights_sha256`, or None when the checker is off."""
    body = {
        "target_output_hash": target_output_hash,
        "check_kind": check_kind,
        "rubric_sha256": rubric_sha256,
        "rule_pack_hash": rule_pack_hash,
        "prompt_version": prompt_version,
        "reviewer_model_id": reviewer_model_id,
        "checker": checker or "off",
        "order": order,
        "trial_policy": trial_policy,
    }
    return hashlib.sha256(canonical_json(body).encode()).hexdigest()
