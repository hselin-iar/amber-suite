"""Create the scoped schedule delivery risk store tables."""

import sqlalchemy as sa
from alembic import op

revision = "b5_sr_store"
down_revision = "a12_dp_store"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sr_schedule_version",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("schedule_version_id", sa.String(), primary_key=True),
        sa.Column("document_id", sa.String(), nullable=False),
        sa.Column("document_version_hash", sa.String(), nullable=False),
        sa.Column("format", sa.String(), nullable=False),
        sa.Column("reader", sa.String(), nullable=False),
        sa.Column("data_date", sa.Date(), nullable=False),
        sa.Column("project_finish_ref", sa.String(), nullable=False),
        sa.Column("baseline_present", sa.Boolean(), nullable=False),
        sa.Column("lag_calendar", sa.String(), nullable=False),
        sa.Column("progressed_mode", sa.String(), nullable=False),
        sa.Column("total_float_mode", sa.String(), nullable=False),
        sa.Column("reader_agreement", sa.Boolean(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_sr_schedule_version_scope_id_document_version_hash"),
        "sr_schedule_version",
        ["scope_id", "document_version_hash"],
    )

    op.create_table(
        "sr_activity",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("schedule_version_id", sa.String(), primary_key=True),
        sa.Column("activity_ref", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("wbs_path", sa.String(), nullable=False),
        sa.Column("activity_type", sa.String(), nullable=False),
        sa.Column("original_duration_wd", sa.String(), nullable=False),
        sa.Column("remaining_duration_wd", sa.String(), nullable=False),
        sa.Column("total_float_wd", sa.String(), nullable=True),
        sa.Column("constraint_type", sa.String(), nullable=True),
        sa.Column("constraint_date", sa.Date(), nullable=True),
        sa.Column("calendar_id", sa.String(), nullable=True),
        sa.Column("row_ordinal", sa.Integer(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "sr_relationship",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("schedule_version_id", sa.String(), primary_key=True),
        sa.Column("pred_ref", sa.String(), primary_key=True),
        sa.Column("succ_ref", sa.String(), primary_key=True),
        sa.Column("rel_type", sa.String(), primary_key=True),
        sa.Column("lag_wd", sa.String(), nullable=False),
        sa.Column("lag_raw", sa.String(), nullable=False),
        sa.Column("lag_raw_unit", sa.String(), nullable=False),
        sa.Column("lag_is_elapsed", sa.Boolean(), nullable=False),
        sa.Column("lag_is_percent", sa.Boolean(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "sr_calendar",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("schedule_version_id", sa.String(), primary_key=True),
        sa.Column("calendar_id", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("hours_per_day", sa.String(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "sr_cpm_run",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("computation_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("schedule_version_id", sa.String(), nullable=False),
        sa.Column("engine", sa.String(), nullable=False),
        sa.Column("finish_date", sa.Date(), nullable=False),
        sa.Column("finish_ref", sa.String(), nullable=False),
        sa.Column("results_ref", sa.String(), nullable=True),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_sr_cpm_run_scope_id_schedule_version_id_run_id"),
        "sr_cpm_run",
        ["scope_id", "schedule_version_id", "run_id"],
    )

    op.create_table(
        "sr_item_link",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("schedule_version_id", sa.String(), primary_key=True),
        sa.Column("item_id", sa.String(), primary_key=True),
        sa.Column("chain_stage", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("activity_ref", sa.String(), nullable=False),
        sa.Column("link_basis", sa.String(), nullable=False),
        sa.Column("link_status", sa.String(), nullable=False),
        sa.Column("decision_ref", sa.String(), nullable=True),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "sr_procurement_chain",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), primary_key=True),
        sa.Column("item_id", sa.String(), primary_key=True),
        sa.Column("schedule_version_id", sa.String(), nullable=False),
        sa.Column("lead_time_result_id", sa.String(), nullable=True),
        sa.Column("single_bar", sa.Boolean(), nullable=False),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "sr_item_evaluation",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), primary_key=True),
        sa.Column("item_id", sa.String(), primary_key=True),
        sa.Column("scenario_key", sa.String(), primary_key=True),
        sa.Column("schedule_version_id", sa.String(), nullable=False),
        sa.Column("risk_class", sa.String(), nullable=False),
        sa.Column("output_hash", sa.String(), nullable=False),
        sa.Column("need_by_date", sa.Date(), nullable=True),
        sa.Column("controlling_activity_ref", sa.String(), nullable=True),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "sr_risk_run",
        sa.Column("scope_id", sa.String(), primary_key=True),
        sa.Column("computation_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("schedule_version_id", sa.String(), nullable=False),
        sa.Column("scenario_key", sa.String(), nullable=False),
        sa.Column("iterations", sa.Integer(), nullable=False),
        sa.Column("seed", sa.BigInteger(), nullable=False),
        sa.Column("finish_p50_date", sa.Date(), nullable=False),
        sa.Column("finish_p80_date", sa.Date(), nullable=False),
        sa.Column("sensitivity_delta_p80_wd", sa.Integer(), nullable=False),
        sa.Column("shape_sensitive", sa.Boolean(), nullable=False),
        sa.Column("results_ref", sa.String(), nullable=True),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        op.f("ix_sr_risk_run_scope_id_schedule_version_id_run_id"),
        "sr_risk_run",
        ["scope_id", "schedule_version_id", "run_id"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_sr_risk_run_scope_id_schedule_version_id_run_id"), table_name="sr_risk_run"
    )
    op.drop_table("sr_risk_run")
    op.drop_table("sr_item_evaluation")
    op.drop_table("sr_procurement_chain")
    op.drop_table("sr_item_link")
    op.drop_index(
        op.f("ix_sr_cpm_run_scope_id_schedule_version_id_run_id"), table_name="sr_cpm_run"
    )
    op.drop_table("sr_cpm_run")
    op.drop_table("sr_calendar")
    op.drop_table("sr_relationship")
    op.drop_table("sr_activity")
    op.drop_index(
        op.f("ix_sr_schedule_version_scope_id_document_version_hash"),
        table_name="sr_schedule_version",
    )
    op.drop_table("sr_schedule_version")
