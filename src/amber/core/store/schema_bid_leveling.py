"""Scoped bid leveling tables (DOC3-bid_leveling §P.5, §S.6)."""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Index,
    Integer,
    Numeric,
    String,
    Table,
    Text,
)

from amber.core.store.schema import UtcDateTime, metadata


def _bl_json_table(
    name: str, key_col: str, *, extra_cols: tuple[Column[object], ...] = ()
) -> Table:
    return Table(
        name,
        metadata,
        Column("scope_id", String, primary_key=True),
        Column("result_id", String, primary_key=True),
        Column(key_col, String, primary_key=True),
        *extra_cols,
        Column("record", JSON, nullable=False),
        Column("created_at", UtcDateTime(), nullable=False),
        Index(None, "scope_id", "result_id"),
    )


bl_scope_baseline = Table(
    "bl_scope_baseline",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("baseline_id", String, primary_key=True),
    Column("package_id", String, nullable=False),
    Column("result_id", String, nullable=False),
    Column("version", Integer, nullable=False, default=1),
    Column("currency_status", String, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "scope_id", "package_id"),
)

bl_baseline_line = Table(
    "bl_baseline_line",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("baseline_id", String, primary_key=True),
    Column("baseline_line_id", String, primary_key=True),
    Column("result_id", String, nullable=False),
    Column("spec_ref", String, nullable=False),
    Column("required_by", String, nullable=False),
    Column("superseded_by", String, nullable=True),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "scope_id", "baseline_id"),
)

bl_bid = Table(
    "bl_bid",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("bidder_id", String, primary_key=True),
    Column("package_id", String, nullable=False),
    Column("company_id", String, nullable=True),
    Column("currency", String, nullable=False),
    Column("bidder_state", String, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "scope_id", "package_id"),
)

bl_clause = _bl_json_table("bl_clause", "clause_id")
bl_bid_term = _bl_json_table(
    "bl_bid_term",
    "term_id",
    extra_cols=(Column("bidder_id", String, nullable=False),),
)
bl_delivery_claim = _bl_json_table(
    "bl_delivery_claim",
    "claim_id",
    extra_cols=(Column("bidder_id", String, nullable=False),),
)
bl_line_mapping = _bl_json_table(
    "bl_line_mapping",
    "mapping_id",
    extra_cols=(
        Column("bidder_id", String, nullable=False),
        Column("baseline_line_id", String, nullable=False),
    ),
)
bl_bidder_identity = _bl_json_table(
    "bl_bidder_identity",
    "bidder_id",
    extra_cols=(Column("company_id", String, nullable=True),),
)
bl_entity_binding = _bl_json_table(
    "bl_entity_binding",
    "bidder_id",
    extra_cols=(
        Column("company_id", String, nullable=False),
        Column("source_finding_id", String, nullable=False),
    ),
)

# Tables with price_view-gated numeric / text columns (§P.5)
bl_bid_line = Table(
    "bl_bid_line",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("bid_line_id", String, primary_key=True),
    Column("bidder_id", String, nullable=False),
    Column("baseline_line_id", String, nullable=True),
    Column("kind", String, nullable=False),
    Column("amount", Numeric(18, 4), nullable=True),
    Column("currency", String, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "baseline_line_id", "bidder_id"),
)

bl_adjustment = Table(
    "bl_adjustment",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("adj_id", String, primary_key=True),
    Column("bidder_id", String, nullable=False),
    Column("baseline_line_id", String, nullable=False),
    Column("bucket", String, nullable=False),
    Column("low", Numeric(18, 4), nullable=True),
    Column("high", Numeric(18, 4), nullable=True),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "scope_id", "bidder_id"),
)

bl_leveled_range = Table(
    "bl_leveled_range",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("bidder_id", String, primary_key=True),
    Column("base", Numeric(18, 4), nullable=False),
    Column("stated_sum", Numeric(18, 4), nullable=False),
    Column("est_low", Numeric(18, 4), nullable=False),
    Column("est_high", Numeric(18, 4), nullable=False),
    Column("low", Numeric(18, 4), nullable=False),
    Column("high", Numeric(18, 4), nullable=False),
    Column("unpriced_count", Integer, nullable=False),
    Column("range_open", Boolean, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "scope_id", "result_id"),
)

bl_commercial_risk = Table(
    "bl_commercial_risk",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("risk_id", String, primary_key=True),
    Column("bidder_id", String, nullable=False),
    Column("c_code", String, nullable=False),
    Column("exposure_low", Numeric(18, 4), nullable=True),
    Column("exposure_trend", Numeric(18, 4), nullable=True),
    Column("exposure_high", Numeric(18, 4), nullable=True),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "scope_id", "bidder_id"),
)

bl_screen_row = Table(
    "bl_screen_row",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("screen_row_id", String, primary_key=True),
    Column("bidder_id", String, nullable=False),
    Column("screen_id", String, nullable=False),
    Column("distance_pct", Numeric(12, 6), nullable=True),
    Column("fired", Boolean, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "scope_id", "bidder_id"),
)

bl_clarification_draft = Table(
    "bl_clarification_draft",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("draft_id", String, primary_key=True),
    Column("bidder_id", String, nullable=False),
    Column("text", Text, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "scope_id", "bidder_id"),
)

bl_index_snapshot_ref = _bl_json_table(
    "bl_index_snapshot_ref",
    "snapshot_id",
)

TABLES = (
    bl_scope_baseline,
    bl_baseline_line,
    bl_bid,
    bl_clause,
    bl_bid_term,
    bl_delivery_claim,
    bl_line_mapping,
    bl_bidder_identity,
    bl_entity_binding,
    bl_bid_line,
    bl_adjustment,
    bl_leveled_range,
    bl_commercial_risk,
    bl_screen_row,
    bl_clarification_draft,
    bl_index_snapshot_ref,
)
