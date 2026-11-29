"""Scoped product-discovery tables (DOC3 product discovery P.5)."""

from sqlalchemy import JSON, Boolean, Column, Date, Integer, String, Table, Text

from amber.core.store.schema import UtcDateTime, metadata

pd_requirement = Table(
    "pd_requirement",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("requirement_id", String, primary_key=True),
    Column("created_at", UtcDateTime(), nullable=False),
    Column("requirement_set_id", String, nullable=False),
    Column("parameter", String, nullable=False),
    Column("operator", String, nullable=False),
    Column("value_json", JSON, nullable=False),
    Column("unit_ucum", String, nullable=True),
    Column("condition_json", JSON, nullable=False),
    Column("requirement_class", String, nullable=False),
    Column("source", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("must_match", Boolean, nullable=False),
    Column("evidence_id", String, nullable=True),
    Column("modal_words_json", JSON, nullable=False),
)


pd_clause = Table(
    "pd_clause",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("item_id", String, primary_key=True),
    Column("created_at", UtcDateTime(), nullable=False),
    Column("outcome", String, nullable=False),
    Column("keyword_outcome", String, nullable=True),
    Column("phase", String, nullable=True),
    Column("document_id", String, nullable=True),
    Column("evidence_ids_json", JSON, nullable=False),
    Column("request_window_days", Integer, nullable=True),
    Column("decision_window_days", Integer, nullable=True),
    Column("required_fields_json", JSON, nullable=False),
)


pd_candidate = Table(
    "pd_candidate",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("candidate_ref", String, primary_key=True),
    Column("created_at", UtcDateTime(), nullable=False),
    Column("product_id", String, nullable=False),
    Column("product_version", String, nullable=False),
    Column("identity_status", String, nullable=False),
    Column("source_kind", String, nullable=False),
    Column("source_document_id", String, nullable=True),
    Column("fetch_receipt_id", String, nullable=True),
    Column("doc_revision_date", Date, nullable=True),
    Column("gate_report_id", String, nullable=False),
    Column("released", Boolean, nullable=False),
    Column("pending_possible_match", Boolean, nullable=False),
)


pd_value = Table(
    "pd_value",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("candidate_ref", String, primary_key=True),
    Column("requirement_id", String, primary_key=True),
    Column("evidence_id", String, primary_key=True),
    Column("created_at", UtcDateTime(), nullable=False),
    Column("value_json", JSON, nullable=False),
    Column("condition_json", JSON, nullable=False),
    Column("original_string", Text, nullable=False),
    Column("evidence_level", String, nullable=False),
)


pd_cell = Table(
    "pd_cell",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("requirement_id", String, primary_key=True),
    Column("product_id", String, primary_key=True),
    Column("created_at", UtcDateTime(), nullable=False),
    Column("status", String, nullable=False),
    Column("comparison_rule_id", String, nullable=True),
    Column("reason_codes_json", JSON, nullable=False),
    Column("delta_pct", String, nullable=True),
    Column("evidence_level", String, nullable=True),
)


pd_search_trace = Table(
    "pd_search_trace",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("trace_id", String, primary_key=True),
    Column("created_at", UtcDateTime(), nullable=False),
    Column("run_id", String, nullable=False),
    Column("query_hash", String, nullable=False),
    Column("query_fields_json", JSON, nullable=False),
    Column("provider", String, nullable=False),
    Column("result_count", Integer, nullable=False),
    Column("receipt_ids_json", JSON, nullable=False),
)


pd_gate_report = Table(
    "pd_gate_report",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("gate_report_id", String, primary_key=True),
    Column("created_at", UtcDateTime(), nullable=False),
    Column("candidate_ref", String, nullable=False),
    Column("gates_json", JSON, nullable=False),
    Column("identity_status", String, nullable=True),
    Column("released", Boolean, nullable=False),
    Column("caught_fabrication", Boolean, nullable=False),
    Column("fetch_receipt_id", String, nullable=True),
)
