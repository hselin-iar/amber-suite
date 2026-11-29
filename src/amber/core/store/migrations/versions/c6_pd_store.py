"""Create the scoped product-discovery store tables."""

import sqlalchemy as sa
from alembic import op

revision = "c6_pd_store"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pd_requirement",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("requirement_id", sa.String(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("requirement_set_id", sa.String(), nullable=False),
        sa.Column("parameter", sa.String(), nullable=False),
        sa.Column("operator", sa.String(), nullable=False),
        sa.Column("value_json", sa.JSON(), nullable=False),
        sa.Column("unit_ucum", sa.String(), nullable=True),
        sa.Column("condition_json", sa.JSON(), nullable=False),
        sa.Column("requirement_class", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("must_match", sa.Boolean(), nullable=False),
        sa.Column("evidence_id", sa.String(), nullable=True),
        sa.Column("modal_words_json", sa.JSON(), nullable=False),
    )
    op.create_table(
        "pd_clause",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("item_id", sa.String(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("keyword_outcome", sa.String(), nullable=True),
        sa.Column("phase", sa.String(), nullable=True),
        sa.Column("document_id", sa.String(), nullable=True),
        sa.Column("evidence_ids_json", sa.JSON(), nullable=False),
        sa.Column("request_window_days", sa.Integer(), nullable=True),
        sa.Column("decision_window_days", sa.Integer(), nullable=True),
        sa.Column("required_fields_json", sa.JSON(), nullable=False),
    )
    op.create_table(
        "pd_candidate",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("candidate_ref", sa.String(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("product_id", sa.String(), nullable=False),
        sa.Column("product_version", sa.String(), nullable=False),
        sa.Column("identity_status", sa.String(), nullable=False),
        sa.Column("source_kind", sa.String(), nullable=False),
        sa.Column("source_document_id", sa.String(), nullable=True),
        sa.Column("fetch_receipt_id", sa.String(), nullable=True),
        sa.Column("doc_revision_date", sa.Date(), nullable=True),
        sa.Column("gate_report_id", sa.String(), nullable=False),
        sa.Column("released", sa.Boolean(), nullable=False),
        sa.Column("pending_possible_match", sa.Boolean(), nullable=False),
    )
    op.create_table(
        "pd_value",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("candidate_ref", sa.String(), primary_key=True),
        sa.Column("requirement_id", sa.String(), primary_key=True),
        sa.Column("evidence_id", sa.String(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value_json", sa.JSON(), nullable=False),
        sa.Column("condition_json", sa.JSON(), nullable=False),
        sa.Column("original_string", sa.Text(), nullable=False),
        sa.Column("evidence_level", sa.String(), nullable=False),
    )
    op.create_table(
        "pd_cell",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("requirement_id", sa.String(), primary_key=True),
        sa.Column("product_id", sa.String(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("comparison_rule_id", sa.String(), nullable=True),
        sa.Column("reason_codes_json", sa.JSON(), nullable=False),
        sa.Column("delta_pct", sa.String(), nullable=True),
        sa.Column("evidence_level", sa.String(), nullable=True),
    )
    op.create_table(
        "pd_search_trace",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("trace_id", sa.String(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("query_hash", sa.String(), nullable=False),
        sa.Column("query_fields_json", sa.JSON(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("result_count", sa.Integer(), nullable=False),
        sa.Column("receipt_ids_json", sa.JSON(), nullable=False),
    )
    op.create_table(
        "pd_gate_report",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("gate_report_id", sa.String(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("candidate_ref", sa.String(), nullable=False),
        sa.Column("gates_json", sa.JSON(), nullable=False),
        sa.Column("identity_status", sa.String(), nullable=True),
        sa.Column("released", sa.Boolean(), nullable=False),
        sa.Column("caught_fabrication", sa.Boolean(), nullable=False),
        sa.Column("fetch_receipt_id", sa.String(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("pd_gate_report")
    op.drop_table("pd_search_trace")
    op.drop_table("pd_cell")
    op.drop_table("pd_value")
    op.drop_table("pd_candidate")
    op.drop_table("pd_clause")
    op.drop_table("pd_requirement")
