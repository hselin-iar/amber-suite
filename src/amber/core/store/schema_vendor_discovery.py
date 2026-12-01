"""Scoped vendor-discovery working tables (DOC3 vendor discovery P.5)."""

from sqlalchemy import JSON, Boolean, Column, ForeignKey, Integer, String, Table

from amber.core.store.schema import UtcDateTime, metadata

vd_candidate = Table(
    "vd_candidate",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("run_id", String, primary_key=True),
    Column("candidate_id", String, primary_key=True),
    Column("listing_json", JSON, nullable=False),
    Column("keep", Boolean, nullable=False),
    Column("reason_code", String, nullable=False),
    Column("cluster_id", String),
    Column("created_at", UtcDateTime(), nullable=False),
)
vd_lead = Table(
    "vd_lead",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("run_id", String, primary_key=True),
    Column("lead_id", String, primary_key=True),
    Column("result_id", String, nullable=False),
    Column("surface_name", String, nullable=False),
    Column("evidence_ids_json", JSON, nullable=False),
    Column("reason_code", String, nullable=False),
)
vd_fetch_receipt_seal = Table(
    "vd_fetch_receipt_seal",
    metadata,
    Column("receipt_id", String, ForeignKey("fetch_receipt.receipt_id"), primary_key=True),
    Column("scope_id", String, nullable=False),
    Column("run_id", String, nullable=False),
    Column("request_id", String, nullable=False),
    Column("source_id", String, nullable=False),
    Column("robots_decision", String, nullable=False),
    Column("hmac", String, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
)
vd_stated_record = Table(
    "vd_stated_record",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("run_id", String, primary_key=True),
    Column("record_ref", String, primary_key=True),
    Column("request_id", String, nullable=False),
    Column("surface_name", String, nullable=False),
    Column("postal_code", String),
    Column("country", String),
    Column("domain", String),
    Column("identifiers_json", JSON, nullable=False),
    Column("source_ref_json", JSON, nullable=False),
    Column("result_id", String, nullable=False),
)
vd_pending_decision_cursor = Table(
    "vd_pending_decision_cursor",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("last_decision_seq", Integer, nullable=False),
    Column("updated_at", UtcDateTime(), nullable=False),
)
TABLES = (
    vd_candidate,
    vd_lead,
    vd_fetch_receipt_seal,
    vd_stated_record,
    vd_pending_decision_cursor,
)
