"""Scoped reviewer tables on shared MetaData (DOC3-reviewer_challenger §P.5).

`reviewer_review_link.state`, and the answer columns of `reviewer_spot_check`, are
coordinator-written; the specialist repo only ever creates rows with `state = 'open'`.
"""

from __future__ import annotations

from sqlalchemy import JSON, Column, Float, Index, Integer, String, Table

from amber.core.store.schema import UtcDateTime, metadata

__all__ = [
    "reviewer_checker_result",
    "reviewer_review_link",
    "reviewer_review_trial",
    "reviewer_rubric",
    "reviewer_spot_check",
]

reviewer_review_link = Table(
    "reviewer_review_link",
    metadata,
    Column("review_finding_id", String, primary_key=True),
    Column("target_finding_id", String, primary_key=True),
    Column("scope_id", String, nullable=False),
    Column("result_id", String, nullable=False),
    Column("target_subject_key", String, nullable=False),
    Column("target_output_hash", String, nullable=False),
    Column("check_kind", String, nullable=False),
    Column("verdict", String, nullable=False),
    Column("rubric_version", String, nullable=False),
    Column("heterogeneity", String, nullable=False),
    Column("round_no", Integer, nullable=False),
    Column("correlation_id", String, nullable=False),
    Column("parent_correlation_id", String, nullable=True),
    Column("state", String, nullable=False),
    Column("decision_ref", String, nullable=True),
    Column("cache_key", String, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "target_finding_id", "state"),
    Index(None, "target_output_hash", "rubric_version"),
    Index(None, "target_subject_key", "round_no"),
    Index(None, "cache_key"),
)

reviewer_review_trial = Table(
    "reviewer_review_trial",
    metadata,
    Column("review_finding_id", String, primary_key=True),
    Column("trial_no", Integer, primary_key=True),
    Column("order", String, primary_key=True),
    Column("scope_id", String, nullable=False),
    Column("result_id", String, nullable=False),
    Column("model_alias", String, nullable=False),
    Column("model_id", String, nullable=False),
    Column("provider", String, nullable=False),
    Column("family", String, nullable=False),
    Column("prompt_version", String, nullable=False),
    Column("span_order_seed", Integer, nullable=False),
    Column("statement_answers", JSON, nullable=False),
    Column("verdict", String, nullable=False),
    Column("evidence_ids", JSON, nullable=False),
    Column("tokens_in", Integer, nullable=False),
    Column("tokens_out", Integer, nullable=False),
    Column("duration_ms", Integer, nullable=False),
    Column("blob_ref", String, nullable=True),
    Column("created_at", UtcDateTime(), nullable=False),
)

reviewer_checker_result = Table(
    "reviewer_checker_result",
    metadata,
    Column("review_finding_id", String, primary_key=True),
    Column("claim_sentence_idx", Integer, primary_key=True),
    Column("scope_id", String, nullable=False),
    Column("result_id", String, nullable=False),
    Column("checker_id", String, nullable=False),
    Column("checker_version", String, nullable=False),
    Column("weights_sha256", String, nullable=False),
    Column("family", String, nullable=False),
    Column("claim_sentence_hash", String, nullable=False),
    Column("span_hash", String, nullable=False),
    Column("chunk_count", Integer, nullable=False),
    Column("label", String, nullable=False),
    Column("raw_score", Float, nullable=True),
    Column("skipped_reason", String, nullable=True),
    Column("duration_ms", Integer, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
)

reviewer_spot_check = Table(
    "reviewer_spot_check",
    metadata,
    Column("spot_check_id", String, primary_key=True),
    Column("scope_id", String, nullable=False),
    Column("result_id", String, nullable=False),
    Column("finding_id", String, nullable=False),
    Column("package_id", String, nullable=False),
    Column("sampled_at", UtcDateTime(), nullable=False),
    Column("seed", Integer, nullable=False),
    Column("sample_rule", String, nullable=False),
    Column("answered_by", String, nullable=True),
    Column("answer", String, nullable=True),
    Column("answered_at", UtcDateTime(), nullable=True),
    Column("decision_ref", String, nullable=True),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "package_id"),
)

reviewer_rubric = Table(
    "reviewer_rubric",
    metadata,
    Column("rubric_version", String, primary_key=True),
    Column("items", JSON, nullable=False),
    Column("worked_examples", JSON, nullable=False),
    Column("owner", String, nullable=False),
    Column("frozen_at", UtcDateTime(), nullable=False),
    Column("sha256", String, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
)
