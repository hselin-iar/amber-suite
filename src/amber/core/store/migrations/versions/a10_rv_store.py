"""Create the scoped reviewer store tables (A10, DOC3-reviewer_challenger §P.5)."""

import sqlalchemy as sa
from alembic import op

revision = "a10_rv_store"
down_revision = "b4_sc_store"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "reviewer_review_link",
        sa.Column("review_finding_id", sa.String(), nullable=False),
        sa.Column("target_finding_id", sa.String(), nullable=False),
        sa.Column("scope_id", sa.String(), nullable=False),
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("target_subject_key", sa.String(), nullable=False),
        sa.Column("target_output_hash", sa.String(), nullable=False),
        sa.Column("check_kind", sa.String(), nullable=False),
        sa.Column("verdict", sa.String(), nullable=False),
        sa.Column("rubric_version", sa.String(), nullable=False),
        sa.Column("heterogeneity", sa.String(), nullable=False),
        sa.Column("round_no", sa.Integer(), nullable=False),
        sa.Column("correlation_id", sa.String(), nullable=False),
        sa.Column("parent_correlation_id", sa.String(), nullable=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("decision_ref", sa.String(), nullable=True),
        sa.Column("cache_key", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint(
            "review_finding_id", "target_finding_id", name=op.f("pk_reviewer_review_link")
        ),
    )
    op.create_index(
        op.f("ix_reviewer_review_link_target_finding_id_state"),
        "reviewer_review_link",
        ["target_finding_id", "state"],
    )
    op.create_index(
        op.f("ix_reviewer_review_link_target_output_hash_rubric_version"),
        "reviewer_review_link",
        ["target_output_hash", "rubric_version"],
    )
    op.create_index(
        op.f("ix_reviewer_review_link_target_subject_key_round_no"),
        "reviewer_review_link",
        ["target_subject_key", "round_no"],
    )
    op.create_index(
        op.f("ix_reviewer_review_link_cache_key"), "reviewer_review_link", ["cache_key"]
    )

    op.create_table(
        "reviewer_review_trial",
        sa.Column("review_finding_id", sa.String(), nullable=False),
        sa.Column("trial_no", sa.Integer(), nullable=False),
        sa.Column("order", sa.String(), nullable=False),
        sa.Column("scope_id", sa.String(), nullable=False),
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("model_alias", sa.String(), nullable=False),
        sa.Column("model_id", sa.String(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("family", sa.String(), nullable=False),
        sa.Column("prompt_version", sa.String(), nullable=False),
        sa.Column("span_order_seed", sa.Integer(), nullable=False),
        sa.Column("statement_answers", sa.JSON(), nullable=False),
        sa.Column("verdict", sa.String(), nullable=False),
        sa.Column("evidence_ids", sa.JSON(), nullable=False),
        sa.Column("tokens_in", sa.Integer(), nullable=False),
        sa.Column("tokens_out", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("blob_ref", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint(
            "review_finding_id", "trial_no", "order", name=op.f("pk_reviewer_review_trial")
        ),
    )

    op.create_table(
        "reviewer_checker_result",
        sa.Column("review_finding_id", sa.String(), nullable=False),
        sa.Column("claim_sentence_idx", sa.Integer(), nullable=False),
        sa.Column("scope_id", sa.String(), nullable=False),
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("checker_id", sa.String(), nullable=False),
        sa.Column("checker_version", sa.String(), nullable=False),
        sa.Column("weights_sha256", sa.String(), nullable=False),
        sa.Column("family", sa.String(), nullable=False),
        sa.Column("claim_sentence_hash", sa.String(), nullable=False),
        sa.Column("span_hash", sa.String(), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(), nullable=False),
        sa.Column("raw_score", sa.Float(), nullable=True),
        sa.Column("skipped_reason", sa.String(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint(
            "review_finding_id", "claim_sentence_idx", name=op.f("pk_reviewer_checker_result")
        ),
    )

    op.create_table(
        "reviewer_spot_check",
        sa.Column("spot_check_id", sa.String(), nullable=False),
        sa.Column("scope_id", sa.String(), nullable=False),
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("finding_id", sa.String(), nullable=False),
        sa.Column("package_id", sa.String(), nullable=False),
        sa.Column("sampled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("sample_rule", sa.String(), nullable=False),
        sa.Column("answered_by", sa.String(), nullable=True),
        sa.Column("answer", sa.String(), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_ref", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("spot_check_id", name=op.f("pk_reviewer_spot_check")),
    )
    op.create_index(
        op.f("ix_reviewer_spot_check_package_id"), "reviewer_spot_check", ["package_id"]
    )

    op.create_table(
        "reviewer_rubric",
        sa.Column("rubric_version", sa.String(), nullable=False),
        sa.Column("items", sa.JSON(), nullable=False),
        sa.Column("worked_examples", sa.JSON(), nullable=False),
        sa.Column("owner", sa.String(), nullable=False),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sha256", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("rubric_version", name=op.f("pk_reviewer_rubric")),
    )


def downgrade() -> None:
    op.drop_table("reviewer_rubric")
    op.drop_index(op.f("ix_reviewer_spot_check_package_id"), table_name="reviewer_spot_check")
    op.drop_table("reviewer_spot_check")
    op.drop_table("reviewer_checker_result")
    op.drop_table("reviewer_review_trial")
    op.drop_index(op.f("ix_reviewer_review_link_cache_key"), table_name="reviewer_review_link")
    op.drop_index(
        op.f("ix_reviewer_review_link_target_subject_key_round_no"),
        table_name="reviewer_review_link",
    )
    op.drop_index(
        op.f("ix_reviewer_review_link_target_output_hash_rubric_version"),
        table_name="reviewer_review_link",
    )
    op.drop_index(
        op.f("ix_reviewer_review_link_target_finding_id_state"),
        table_name="reviewer_review_link",
    )
    op.drop_table("reviewer_review_link")
