"""Create the scoped vendor discovery store tables."""

import sqlalchemy as sa
from alembic import op

revision = "c6_vd_store"
down_revision = "c6_lt_store"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "vd_candidate",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), primary_key=True),
        sa.Column("candidate_id", sa.String(), primary_key=True),
        sa.Column("listing_json", sa.JSON(), nullable=False),
        sa.Column("keep", sa.Boolean(), nullable=False),
        sa.Column("reason_code", sa.String(), nullable=False),
        sa.Column("cluster_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "vd_lead",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), primary_key=True),
        sa.Column("lead_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("surface_name", sa.String(), nullable=False),
        sa.Column("evidence_ids_json", sa.JSON(), nullable=False),
        sa.Column("reason_code", sa.String(), nullable=False),
    )
    op.create_table(
        "vd_fetch_receipt_seal",
        sa.Column(
            "receipt_id", sa.String(), sa.ForeignKey("fetch_receipt.receipt_id"), primary_key=True
        ),
        sa.Column("scope_id", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("request_id", sa.String(), nullable=False),
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("robots_decision", sa.String(), nullable=False),
        sa.Column("hmac", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "vd_stated_record",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), primary_key=True),
        sa.Column("record_ref", sa.String(), primary_key=True),
        sa.Column("request_id", sa.String(), nullable=False),
        sa.Column("surface_name", sa.String(), nullable=False),
        sa.Column("postal_code", sa.String(), nullable=True),
        sa.Column("country", sa.String(), nullable=True),
        sa.Column("domain", sa.String(), nullable=True),
        sa.Column("identifiers_json", sa.JSON(), nullable=False),
        sa.Column("source_ref_json", sa.JSON(), nullable=False),
        sa.Column("result_id", sa.String(), nullable=False),
    )
    op.create_table(
        "vd_pending_decision_cursor",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("last_decision_seq", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("vd_pending_decision_cursor")
    op.drop_table("vd_stated_record")
    op.drop_table("vd_fetch_receipt_seal")
    op.drop_table("vd_lead")
    op.drop_table("vd_candidate")
