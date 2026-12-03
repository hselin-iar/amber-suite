"""Scoped schedule delivery risk tables (DOC3 schedule_delivery_risk §P.5, §S.6)."""

from sqlalchemy import JSON, BigInteger, Boolean, Column, Date, Index, Integer, String, Table

from amber.core.store.schema import UtcDateTime, metadata

sr_schedule_version = Table(
    "sr_schedule_version",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("schedule_version_id", String, primary_key=True),
    Column("document_id", String, nullable=False),
    Column("document_version_hash", String, nullable=False),
    Column("format", String, nullable=False),
    Column("reader", String, nullable=False),
    Column("data_date", Date, nullable=False),
    Column("project_finish_ref", String, nullable=False),
    Column("baseline_present", Boolean, nullable=False),
    Column("lag_calendar", String, nullable=False),
    Column("progressed_mode", String, nullable=False),
    Column("total_float_mode", String, nullable=False),
    Column("reader_agreement", Boolean, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "scope_id", "document_version_hash"),
)

sr_activity = Table(
    "sr_activity",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("schedule_version_id", String, primary_key=True),
    Column("activity_ref", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("wbs_path", String, nullable=False),
    Column("activity_type", String, nullable=False),
    Column("original_duration_wd", String, nullable=False),
    Column("remaining_duration_wd", String, nullable=False),
    Column("total_float_wd", String),
    Column("constraint_type", String),
    Column("constraint_date", Date),
    Column("calendar_id", String),
    Column("row_ordinal", Integer, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
)

sr_relationship = Table(
    "sr_relationship",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("schedule_version_id", String, primary_key=True),
    Column("pred_ref", String, primary_key=True),
    Column("succ_ref", String, primary_key=True),
    Column("rel_type", String, primary_key=True),
    Column("lag_wd", String, nullable=False),
    Column("lag_raw", String, nullable=False),
    Column("lag_raw_unit", String, nullable=False),
    Column("lag_is_elapsed", Boolean, nullable=False),
    Column("lag_is_percent", Boolean, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
)

sr_calendar = Table(
    "sr_calendar",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("schedule_version_id", String, primary_key=True),
    Column("calendar_id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("hours_per_day", String, nullable=False),
    Column("is_default", Boolean, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
)

sr_cpm_run = Table(
    "sr_cpm_run",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("computation_id", String, primary_key=True),
    Column("run_id", String, nullable=False),
    Column("schedule_version_id", String, nullable=False),
    Column("engine", String, nullable=False),
    Column("finish_date", Date, nullable=False),
    Column("finish_ref", String, nullable=False),
    Column("results_ref", String),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "scope_id", "schedule_version_id", "run_id"),
)

sr_item_link = Table(
    "sr_item_link",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("schedule_version_id", String, primary_key=True),
    Column("item_id", String, primary_key=True),
    Column("chain_stage", String, primary_key=True),
    Column("run_id", String, nullable=False),
    Column("activity_ref", String, nullable=False),
    Column("link_basis", String, nullable=False),
    Column("link_status", String, nullable=False),
    Column("decision_ref", String),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
)

sr_procurement_chain = Table(
    "sr_procurement_chain",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("run_id", String, primary_key=True),
    Column("item_id", String, primary_key=True),
    Column("schedule_version_id", String, nullable=False),
    Column("lead_time_result_id", String),
    Column("single_bar", Boolean, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
)

sr_item_evaluation = Table(
    "sr_item_evaluation",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("run_id", String, primary_key=True),
    Column("item_id", String, primary_key=True),
    Column("scenario_key", String, primary_key=True),
    Column("schedule_version_id", String, nullable=False),
    Column("risk_class", String, nullable=False),
    Column("output_hash", String, nullable=False),
    Column("need_by_date", Date),
    Column("controlling_activity_ref", String),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
)

sr_risk_run = Table(
    "sr_risk_run",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("computation_id", String, primary_key=True),
    Column("run_id", String, nullable=False),
    Column("schedule_version_id", String, nullable=False),
    Column("scenario_key", String, nullable=False),
    Column("iterations", Integer, nullable=False),
    Column("seed", BigInteger, nullable=False),
    Column("finish_p50_date", Date, nullable=False),
    Column("finish_p80_date", Date, nullable=False),
    Column("sensitivity_delta_p80_wd", Integer, nullable=False),
    Column("shape_sensitive", Boolean, nullable=False),
    Column("results_ref", String),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "scope_id", "schedule_version_id", "run_id"),
)

TABLES = (
    sr_schedule_version,
    sr_activity,
    sr_relationship,
    sr_calendar,
    sr_cpm_run,
    sr_item_link,
    sr_procurement_chain,
    sr_item_evaluation,
    sr_risk_run,
)
