"""Create the lead-time quote staging table."""

import sqlalchemy as sa
from alembic import op

revision = "c6_lt_store"
down_revision = "c6_pd_store"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lt_quote_staging",
        sa.Column("quote_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("scope_id", sa.String(), nullable=False),
        sa.Column("document_id", sa.String(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_lt_quote_staging_scope_id_run_id"),
        "lt_quote_staging",
        ["scope_id", "run_id"],
    )


def downgrade() -> None:
    op.drop_table("lt_quote_staging")
