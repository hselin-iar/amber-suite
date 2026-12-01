"""Create the scoped pre-qualification store tables."""

import sqlalchemy as sa
from alembic import op

revision = "c6_pq_store"
down_revision = "c6_vd_store"
branch_labels = None
depends_on = None

RECORD_TABLES = (
    ("prequal_criterion", "criterion_id"),
    ("prequal_vendor_evidence_record", "record_id"),
    ("prequal_coi_policy_line", "record_id"),
    ("prequal_safety_year", "record_id"),
    ("prequal_emr_record", "record_id"),
    ("prequal_surety_letter", "record_id"),
    ("prequal_financial_statement", "record_id"),
    ("prequal_licence_record", "record_id"),
    ("prequal_registry_hit", "record_id"),
)


def upgrade() -> None:
    op.create_table(
        "prequal_criteria_set",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("criteria_set_id", sa.String(), primary_key=True),
        sa.Column("package_id", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("hash", sa.String(), nullable=True),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_vendor_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_prequal_criteria_set_scope_id_package_id_state_version"),
        "prequal_criteria_set",
        ["scope_id", "package_id", "state", "version"],
    )
    for table, key in RECORD_TABLES:
        op.create_table(
            table,
            sa.Column("scope_id", sa.String(), primary_key=True),
            sa.Column("result_id", sa.String(), primary_key=True),
            sa.Column(key, sa.String(), primary_key=True),
            sa.Column("company_id", sa.String(), nullable=True),
            sa.Column("record", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
    op.create_table(
        "prequal_prepass",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("document_version_hash", sa.String(), primary_key=True),
        sa.Column("prepass_version", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "prequal_vendor_screen",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("company_id", sa.String(), primary_key=True),
        sa.Column("facts_ref", sa.String(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("prequal_vendor_screen")
    op.drop_table("prequal_prepass")
    for table, _ in reversed(RECORD_TABLES):
        op.drop_table(table)
    op.drop_table("prequal_criteria_set")
