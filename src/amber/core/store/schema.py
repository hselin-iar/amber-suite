"""SQLAlchemy Core tables for every shared entity (DOC2-overall §2.6; DOC3-overall §3.5).

Core tables only. A specialist's own tables live in its own `core/store/schema_<x>.py`, which
defines them on `metadata` below and is imported at the end of this file (one line per
specialist, merged by Track A with that specialist's Alembic revision, one per PR; M2).

Store-only columns beyond the locked models (they never leave the store):
- `scope_id` on result, finding, evidence, open_item, human_decision: the isolation unit every
  `ScopeGuard` read checks (§2.6 "Scope — isolation unit").
- `edge.invalidated_at`: set when the parent was invalidated, so early cutoff never revives a
  child that read the superseded parent directly.
- `trace_blob.content`: the blob bytes; events carry only the `TraceBlobRef`.
Types are SQLite-first and Postgres-compatible (§2.6).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator

__all__ = [
    "APPEND_ONLY_TABLES",
    "UtcDateTime",
    "budget_ledger",
    "company",
    "company_alias",
    "company_identifier",
    "company_link",
    "company_redirect",
    "company_site",
    "doc_table",
    "document",
    "edge",
    "egress_log",
    "evidence",
    "evidence_row",
    "fetch_receipt",
    "finding",
    "finding_evidence",
    "finding_value",
    "human_decision",
    "item",
    "metadata",
    "open_item",
    "package",
    "page",
    "product",
    "project",
    "result",
    "run_event",
    "scope",
    "snapshot",
    "step",
    "token",
    "trace_blob",
]

metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)


class UtcDateTime(TypeDecorator[datetime]):
    """Timezone-aware timestamps: stored as UTC, read back as aware UTC (SQLite keeps no tz).

    A naive datetime is refused: every time comes from `ctx.clock`, which is aware.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime refused by the store; use an aware ctx.clock time")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: Any, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        assert isinstance(value, datetime)
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _ts(name: str, *, nullable: bool = False) -> Column[datetime]:
    return Column(name, UtcDateTime(), nullable=nullable)


# --- Projects, packages and scopes -------------------------------------------------------------

project = Table(
    "project",
    metadata,
    Column("project_id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("jurisdiction_profile_id", String, nullable=False),
    Column("deployment_profile_id", String, nullable=False),
)

package = Table(
    "package",
    metadata,
    Column("package_id", String, primary_key=True),
    Column("project_id", String, ForeignKey("project.project_id"), nullable=False),
    Column("name", String, nullable=False),
    Column("equipment_class", String),
    Column("need_by_date", Date),
)

item = Table(
    "item",
    metadata,
    Column("item_id", String, primary_key=True),
    Column("package_id", String, ForeignKey("package.package_id"), nullable=False),
    Column("spec_section", String),
    Column("quantity", JSON),
    Column("ship_to_region", JSON),
)

scope = Table(
    "scope",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("project_id", String, nullable=False),
    Column("bidder_or_vendor_id", String),
)

# --- Documents ---------------------------------------------------------------------------------

document = Table(
    "document",
    metadata,
    Column("document_id", String, primary_key=True),
    Column("scope_id", String, ForeignKey("scope.scope_id"), nullable=False),
    Column("doc_type", String, nullable=False),
    Column("version", String),
    Column("document_version_hash", String, nullable=False, unique=True),
    Column("path", String),
    Column("page_count", Integer),
    Column("provenance", JSON),
    Index(None, "scope_id"),
)

page = Table(
    "page",
    metadata,
    Column("document_id", String, ForeignKey("document.document_id"), nullable=False),
    Column("page_no", Integer, nullable=False),
    Column("rotation", Integer, nullable=False, default=0),
    Column("text_layer_chars", Integer),
    Column("route", String),  # text | ocr | vlm
    Column("image_path", String),
    PrimaryKeyConstraint("document_id", "page_no"),
)

token = Table(
    "token",
    metadata,
    Column("document_id", String, nullable=False),
    Column("page_no", Integer, nullable=False),
    Column("idx", Integer, nullable=False),
    Column("text", Text, nullable=False),
    Column("x0", Float),
    Column("y0", Float),
    Column("x1", Float),
    Column("y1", Float),
    Column("font", String),
    Column("size", Float),
    Column("color", String),
    PrimaryKeyConstraint("document_id", "page_no", "idx"),
    Index(None, "document_id", "page_no"),
)

doc_table = Table(
    "doc_table",
    metadata,
    Column("table_id", String, primary_key=True),
    Column("document_id", String, ForeignKey("document.document_id"), nullable=False),
    Column("page_span", JSON),
    Column("header", JSON),
    Column("stitched_from", JSON),
)

# --- Evidence, findings and results ------------------------------------------------------------

evidence = Table(
    "evidence",
    metadata,
    Column("evidence_id", String, primary_key=True),
    Column("scope_id", String, nullable=False),
    Column("tier", String, nullable=False),
    Column("side", String, nullable=False),
    Column("document_id", String),
    Column("document_version_hash", String),
    Column("locator", JSON),
    Column("url", String),
    _ts("retrieved_at", nullable=True),
    Column("fetch_receipt_id", String),
    Column("content_hash", String, nullable=False),
    Column("quote", Text, nullable=False),
    Column("normalized", JSON),
    Column("claim_supported", String),
    Column("verified", Boolean, nullable=False),
    Column("verifier_log", JSON),
    Column("data_class", String),
    Index(None, "document_id"),
    Index(None, "scope_id"),
)

result = Table(
    "result",
    metadata,
    Column("result_id", String, primary_key=True),
    Column("request_id", String, nullable=False),
    Column("correlation_id", String, nullable=False),
    Column("specialist", String, nullable=False),
    Column("scope_id", String, nullable=False),
    Column("status", String, nullable=False),
    Column("envelope", JSON, nullable=False),
    Column("model_runtime", JSON),
    Column("run", JSON),
    _ts("created_at"),
    Column("valid_until", Date),
    Index(None, "request_id"),
)

finding = Table(
    "finding",
    metadata,
    Column("finding_id", String, primary_key=True),
    Column("result_id", String, ForeignKey("result.result_id"), nullable=False),
    Column("scope_id", String, nullable=False),
    Column("specialist", String, nullable=False),
    Column("type", String, nullable=False),
    Column("subject_key", String, nullable=False),
    Column("statement", Text, nullable=False),
    Column("severity", String, nullable=False),
    Column("confidence", JSON, nullable=False),
    Column("reviewer_role", String),
    Column("target_finding_ids", JSON, nullable=False, default=list),
    Column("dispute_state", String, nullable=False, default="none"),
    Column("check_status", String),
    Column("freshness", String, nullable=False, default="fresh"),
    Column("payload", JSON, nullable=False, default=dict),
    Column("trace_key", String),
    Column("output_hash", String, nullable=False),
    Index(None, "result_id"),
    Index(None, "freshness"),
    Index(None, "subject_key"),
)

finding_value = Table(
    "finding_value",
    metadata,
    Column("finding_id", String, ForeignKey("finding.finding_id"), nullable=False),
    Column("idx", Integer, nullable=False),
    Column("field", String, nullable=False),
    Column("value", JSON),
    Column("unit", String),
    Column("as_of", Date),
    Column("status", String, nullable=False),
    Column("evidence_ids", JSON, nullable=False, default=list),
    PrimaryKeyConstraint("finding_id", "idx"),
)

finding_evidence = Table(
    "finding_evidence",
    metadata,
    Column("finding_id", String, ForeignKey("finding.finding_id"), nullable=False),
    Column("evidence_id", String, ForeignKey("evidence.evidence_id"), nullable=False),
    Column("idx", Integer, nullable=False),
    PrimaryKeyConstraint("finding_id", "evidence_id"),
    Index(None, "evidence_id"),
)

open_item = Table(
    "open_item",
    metadata,
    Column("open_item_id", String, primary_key=True),
    Column("result_id", String, ForeignKey("result.result_id"), nullable=False),
    Column("scope_id", String, nullable=False),
    Column("reason_code", String, nullable=False),
    Column("needed", Text, nullable=False),
    Column("question", Text, nullable=False),
    Column("answer_schema", JSON, nullable=False),
    Column("from_role", String, nullable=False),
    Column("owner_role", String, nullable=False),
    Column("blocking", Boolean, nullable=False),
    Column("deadline", Date),
    Column("finding_ids", JSON, nullable=False, default=list),
    Column("state", String, nullable=False, default="open"),  # open | answered | withdrawn
    Index(None, "state", "deadline"),
)

human_decision = Table(
    "human_decision",
    metadata,
    Column("decision_id", String, primary_key=True),
    Column("scope_id", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("subject_ref", String, nullable=False),
    Column("subject_hash", String, nullable=False),
    Column("decided_by", String, nullable=False),
    _ts("decided_at"),
    Column("decision", JSON, nullable=False),
    Column("reasons", JSON, nullable=False),
    Index(None, "subject_ref"),
)
"""Append-only: the baseline revision adds triggers that abort UPDATE and DELETE."""

# --- Staleness graph and step ledger -----------------------------------------------------------

edge = Table(
    "edge",
    metadata,
    Column("child_id", String, nullable=False),
    Column("child_kind", String, nullable=False),
    Column("parent_id", String, nullable=False),
    Column("parent_kind", String, nullable=False),
    Column("parent_hash", String, nullable=False),
    _ts("invalidated_at", nullable=True),
    PrimaryKeyConstraint("child_id", "parent_id"),
    Index(None, "parent_id"),
)

step = Table(
    "step",
    metadata,
    Column("idempotency_key", String, primary_key=True),
    Column("request_id", String, nullable=False),
    Column("specialist", String, nullable=False),
    Column("step", String, nullable=False),
    Column("status", String, nullable=False),  # running | done | failed | interrupted
    Column("attempts", Integer, nullable=False, default=1),
    Column("error_class", String),
    Column("input_fingerprint", String, nullable=False),
    Column("output_ref", String),
    UniqueConstraint("request_id", "specialist", "step"),
    Index(None, "request_id"),
    Index(None, "status"),
)

# --- Companies (written only by vendor_discovery mint/redirects; DOC3-vendor_discovery §P.12) --

company = Table(
    "company",
    metadata,
    Column("company_id", String, primary_key=True),
    Column("legal_name", String, nullable=False),
    Column("legal_form", String),
    Column("identity_status", String),
    Column("entity_status", String),
    _ts("status_observed_at", nullable=True),
    _ts("created_at"),
)

company_identifier = Table(
    "company_identifier",
    metadata,
    Column("company_id", String, ForeignKey("company.company_id"), nullable=False),
    Column("scheme", String, nullable=False),
    Column("jurisdiction", String, nullable=False),
    Column("value", String, nullable=False),
    Column("source_id", String, nullable=False),
    Column("evidence_id", String),
    _ts("observed_at"),
    PrimaryKeyConstraint("scheme", "jurisdiction", "value"),
    Index(None, "company_id"),
)

company_alias = Table(
    "company_alias",
    metadata,
    Column("company_id", String, ForeignKey("company.company_id"), nullable=False),
    Column("alias", String, nullable=False),
    Column("alias_kind", String, nullable=False),  # dba | former | transliteration | brand
    Column("source_evidence_id", String),
    PrimaryKeyConstraint("company_id", "alias", "alias_kind"),
    Index(None, "alias"),
)

company_site = Table(
    "company_site",
    metadata,
    Column("site_id", String, primary_key=True),
    Column("company_id", String, ForeignKey("company.company_id"), nullable=False),
    Column("kind", String, nullable=False),
    Column("postal_code", String),
    Column("place", String),
    Column("lat_deg", Float),
    Column("lon_deg", Float),
    Column("precision_km", Float),
    Column("evidence_id", String),
    Index(None, "company_id"),
)

company_link = Table(
    "company_link",
    metadata,
    Column("parent_company_id", String, ForeignKey("company.company_id"), nullable=False),
    Column("child_company_id", String, ForeignKey("company.company_id"), nullable=False),
    Column("kind", String, nullable=False),  # parent_of | related_to
    Column("source_id", String, nullable=False),
    Column("evidence_id", String),
    PrimaryKeyConstraint("parent_company_id", "child_company_id", "kind"),
)

company_redirect = Table(
    "company_redirect",
    metadata,
    Column("old_company_id", String, nullable=False),
    Column("new_company_id", String, ForeignKey("company.company_id"), nullable=False),
    Column("kind", String, nullable=False),  # merge | split
    Column("decision_id", String),
    _ts("at"),
    PrimaryKeyConstraint("old_company_id", "new_company_id"),
)

product = Table(
    "product",
    metadata,
    Column("product_id", String, primary_key=True),
    Column("company_id", String, ForeignKey("company.company_id"), nullable=False),
    Column("model", String, nullable=False),
    Column("variant", String),
    Column("datasheet_document_id", String),
    Column("version", String),
    Index(None, "company_id"),
)

# --- Lead-time evidence rows (DOC2-overall §2.13 CR lead_time-01) ------------------------------

evidence_row = Table(
    "evidence_row",
    metadata,
    Column("row_id", String, primary_key=True),
    Column("source_id", String, nullable=False),
    Column("original_source_key", String),
    Column("original_source_name", String),
    Column("publisher", String),
    Column("url", String),
    Column("publish_date", Date),
    Column("as_of_start", Date),
    Column("as_of_end", Date),
    _ts("retrieved_at", nullable=True),
    Column("page_quote", Text),
    Column("equipment_class", String, nullable=False),
    Column("size_band", String),
    Column("construction", String),
    Column("low_weeks", Float),
    Column("high_weeks", Float),
    Column("point_value", Float),
    Column("open_ended", Boolean, nullable=False, default=False),
    Column("clock_start_event", String),
    Column("clock_end_event", String),
    Column("clock_phrase_quote", Text),
    Column("rank", Integer),
    Column("tier", String),
    Column("verified", Boolean, nullable=False, default=False),
    Column("verifier_log", JSON),
    Column("snapshot_id", String),
    Column("content_hash", String, nullable=False),
    Index(None, "equipment_class"),
)

snapshot = Table(
    "snapshot",
    metadata,
    Column("snapshot_id", String, primary_key=True),
    _ts("created_at"),
    Column("manifest", JSON, nullable=False),
)

# --- Audit, fetch, events, blobs and budgets ---------------------------------------------------

egress_log = Table(
    "egress_log",
    metadata,
    Column("seq", Integer, primary_key=True, autoincrement=False),
    Column("prev_hash", String, nullable=False),
    Column("row_hash", String, nullable=False, unique=True),
    _ts("ts"),
    Column("run_id", String),
    Column("request_id", String),
    Column("correlation_id", String),
    Column("caller", String, nullable=False),
    Column("call_kind", String),
    Column("data_class", String),
    Column("destination", String, nullable=False),
    Column("destination_class", String),
    Column("decision", String, nullable=False),
    Column("rule_id", String),
    Column("reason_code", String),
    Column("payload_hash", String),
    Column("payload_bytes", Integer),
    Column("redaction_map_hash", String),
    Column("model_id", String),
    Column("profile_hash", String),
    Column("latency_ms", Integer),
    Column("channel", String),
    Index(None, "run_id"),
)
"""Hash-chained (CR private_deployment-02); append-only like human_decision."""

fetch_receipt = Table(
    "fetch_receipt",
    metadata,
    Column("receipt_id", String, primary_key=True),
    Column("url", String, nullable=False),
    Column("final_url", String, nullable=False),
    Column("http_status", Integer, nullable=False),
    _ts("fetched_at"),
    Column("content_hash", String, nullable=False),
    Column("warc_record_id", String),
    Column("provider", String, nullable=False),
    Column("terms_decision", String, nullable=False),
    _ts("liveness_checked_at", nullable=True),
    Index(None, "url"),
)

run_event = Table(
    "run_event",
    metadata,
    Column("event_id", String, primary_key=True),
    Column("seq", Integer, nullable=False),
    Column("run_id", String, nullable=False),
    Column("request_id", String, nullable=False),
    Column("correlation_id", String, nullable=False),
    Column("parent_run_id", String),
    Column("span_id", String, nullable=False),
    Column("parent_span_id", String),
    Column("node_id", String),
    Column("edge_id", String),
    Column("specialist", String),
    Column("step_id", String),
    _ts("ts"),
    Column("kind", String, nullable=False),
    Column("payload", JSON, nullable=False),
    Column("payload_hash", String, nullable=False),
    Column("actor", String, nullable=False),
    Column("scope_id", String, nullable=False),
    UniqueConstraint("run_id", "seq"),
    Index(None, "kind", "ts"),
    Index(None, "scope_id"),
)

trace_blob = Table(
    "trace_blob",
    metadata,
    Column("ref", String, primary_key=True),
    Column("scope_id", String, nullable=False),
    Column("sha256", String, nullable=False),
    Column("bytes", Integer, nullable=False),
    Column("data_class", String, nullable=False),
    Column("content", LargeBinary, nullable=False),
    _ts("created_at"),
    Index(None, "scope_id"),
)

budget_ledger = Table(
    "budget_ledger",
    metadata,
    Column("entry_id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String, nullable=False),
    Column("node_id", String),
    Column("step_id", String),
    Column("tools", Integer, nullable=False, default=0),
    Column("tokens", Integer, nullable=False, default=0),
    Column("cost", Float),
    Column("reason", String, nullable=False),  # charge | set_budget
    _ts("ts"),
    Index(None, "run_id"),
)

APPEND_ONLY_TABLES: tuple[str, ...] = ("human_decision", "egress_log")
"""Tables whose UPDATE and DELETE are aborted by triggers (baseline revision)."""

# --- Specialist tables: one import line per specialist, merged by Track A (M2) -----------------

lt_quote_staging = Table(
    "lt_quote_staging",
    metadata,
    Column("quote_id", String, primary_key=True),
    Column("run_id", String, nullable=False),
    Column("scope_id", String, nullable=False),
    Column("document_id", String, nullable=False),
    Column("record", JSON, nullable=False),
    Column("verified", Boolean, nullable=False),
    _ts("created_at"),
    Index(None, "scope_id", "run_id"),
)

from amber.core.store import (  # noqa: E402
    schema_bid_leveling,  # noqa: F401  # pyright: ignore[reportUnusedImport]
    schema_compliance,  # noqa: F401  # pyright: ignore[reportUnusedImport]
    schema_deployment,  # noqa: F401  # pyright: ignore[reportUnusedImport]
    schema_prequal,  # noqa: F401  # pyright: ignore[reportUnusedImport]
    schema_product_discovery,  # noqa: F401  # pyright: ignore[reportUnusedImport]
    schema_reviewer,  # noqa: F401  # pyright: ignore[reportUnusedImport]
    schema_schedule_risk,  # noqa: F401  # pyright: ignore[reportUnusedImport]
    schema_vendor_discovery,  # noqa: F401  # pyright: ignore[reportUnusedImport]
)
