"""Create the scoped bid leveling store tables (B6)."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b6_bl_store"
down_revision = "c6_pq_store"
branch_labels = None
depends_on = None


def _create_json_table(
    name: str,
    key_col: str,
    *extra_cols: sa.Column[object],
) -> None:
    op.create_table(
        name,
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column(key_col, sa.String(), primary_key=True),
        *extra_cols,
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f(f"ix_{name}_scope_id_result_id"),
        name,
        ["scope_id", "result_id"],
    )


def upgrade() -> None:
    op.create_table(
        "bl_scope_baseline",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("baseline_id", sa.String(), primary_key=True),
        sa.Column("package_id", sa.String(), nullable=False),
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("currency_status", sa.String(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_bl_scope_baseline_scope_id_package_id"),
        "bl_scope_baseline",
        ["scope_id", "package_id"],
    )

    op.create_table(
        "bl_baseline_line",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("baseline_id", sa.String(), primary_key=True),
        sa.Column("baseline_line_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("spec_ref", sa.String(), nullable=False),
        sa.Column("required_by", sa.String(), nullable=False),
        sa.Column("superseded_by", sa.String(), nullable=True),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_bl_baseline_line_scope_id_baseline_id"),
        "bl_baseline_line",
        ["scope_id", "baseline_id"],
    )

    op.create_table(
        "bl_bid",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("bidder_id", sa.String(), primary_key=True),
        sa.Column("package_id", sa.String(), nullable=False),
        sa.Column("company_id", sa.String(), nullable=True),
        sa.Column("currency", sa.String(), nullable=False),
        sa.Column("bidder_state", sa.String(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_bl_bid_scope_id_package_id"),
        "bl_bid",
        ["scope_id", "package_id"],
    )

    _create_json_table("bl_clause", "clause_id")
    _create_json_table(
        "bl_bid_term", "term_id", sa.Column("bidder_id", sa.String(), nullable=False)
    )
    _create_json_table(
        "bl_delivery_claim",
        "claim_id",
        sa.Column("bidder_id", sa.String(), nullable=False),
    )
    _create_json_table(
        "bl_line_mapping",
        "mapping_id",
        sa.Column("bidder_id", sa.String(), nullable=False),
        sa.Column("baseline_line_id", sa.String(), nullable=False),
    )
    _create_json_table(
        "bl_bidder_identity",
        "bidder_id",
        sa.Column("company_id", sa.String(), nullable=True),
    )
    _create_json_table(
        "bl_entity_binding",
        "bidder_id",
        sa.Column("company_id", sa.String(), nullable=False),
        sa.Column("source_finding_id", sa.String(), nullable=False),
    )

    op.create_table(
        "bl_bid_line",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("bid_line_id", sa.String(), primary_key=True),
        sa.Column("bidder_id", sa.String(), nullable=False),
        sa.Column("baseline_line_id", sa.String(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("amount", sa.Numeric(18, 4), nullable=True),
        sa.Column("currency", sa.String(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_bl_bid_line_baseline_line_id_bidder_id"),
        "bl_bid_line",
        ["baseline_line_id", "bidder_id"],
    )

    op.create_table(
        "bl_adjustment",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("adj_id", sa.String(), primary_key=True),
        sa.Column("bidder_id", sa.String(), nullable=False),
        sa.Column("baseline_line_id", sa.String(), nullable=False),
        sa.Column("bucket", sa.String(), nullable=False),
        sa.Column("low", sa.Numeric(18, 4), nullable=True),
        sa.Column("high", sa.Numeric(18, 4), nullable=True),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_bl_adjustment_scope_id_bidder_id"),
        "bl_adjustment",
        ["scope_id", "bidder_id"],
    )

    op.create_table(
        "bl_leveled_range",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("bidder_id", sa.String(), primary_key=True),
        sa.Column("base", sa.Numeric(18, 4), nullable=False),
        sa.Column("stated_sum", sa.Numeric(18, 4), nullable=False),
        sa.Column("est_low", sa.Numeric(18, 4), nullable=False),
        sa.Column("est_high", sa.Numeric(18, 4), nullable=False),
        sa.Column("low", sa.Numeric(18, 4), nullable=False),
        sa.Column("high", sa.Numeric(18, 4), nullable=False),
        sa.Column("unpriced_count", sa.Integer(), nullable=False),
        sa.Column("range_open", sa.Boolean(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_bl_leveled_range_scope_id_result_id"),
        "bl_leveled_range",
        ["scope_id", "result_id"],
    )

    op.create_table(
        "bl_commercial_risk",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("risk_id", sa.String(), primary_key=True),
        sa.Column("bidder_id", sa.String(), nullable=False),
        sa.Column("c_code", sa.String(), nullable=False),
        sa.Column("exposure_low", sa.Numeric(18, 4), nullable=True),
        sa.Column("exposure_trend", sa.Numeric(18, 4), nullable=True),
        sa.Column("exposure_high", sa.Numeric(18, 4), nullable=True),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_bl_commercial_risk_scope_id_bidder_id"),
        "bl_commercial_risk",
        ["scope_id", "bidder_id"],
    )

    op.create_table(
        "bl_screen_row",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("screen_row_id", sa.String(), primary_key=True),
        sa.Column("bidder_id", sa.String(), nullable=False),
        sa.Column("screen_id", sa.String(), nullable=False),
        sa.Column("distance_pct", sa.Numeric(12, 6), nullable=True),
        sa.Column("fired", sa.Boolean(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_bl_screen_row_scope_id_bidder_id"),
        "bl_screen_row",
        ["scope_id", "bidder_id"],
    )

    op.create_table(
        "bl_clarification_draft",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("result_id", sa.String(), primary_key=True),
        sa.Column("draft_id", sa.String(), primary_key=True),
        sa.Column("bidder_id", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_bl_clarification_draft_scope_id_bidder_id"),
        "bl_clarification_draft",
        ["scope_id", "bidder_id"],
    )

    _create_json_table("bl_index_snapshot_ref", "snapshot_id")


def downgrade() -> None:
    op.drop_table("bl_index_snapshot_ref")
    op.drop_table("bl_clarification_draft")
    op.drop_table("bl_screen_row")
    op.drop_table("bl_commercial_risk")
    op.drop_table("bl_leveled_range")
    op.drop_table("bl_adjustment")
    op.drop_table("bl_bid_line")
    op.drop_table("bl_entity_binding")
    op.drop_table("bl_bidder_identity")
    op.drop_table("bl_line_mapping")
    op.drop_table("bl_delivery_claim")
    op.drop_table("bl_bid_term")
    op.drop_table("bl_clause")
    op.drop_table("bl_bid")
    op.drop_table("bl_baseline_line")
    op.drop_table("bl_scope_baseline")
