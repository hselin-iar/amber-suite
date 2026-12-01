"""Scoped pre-qualification tables (DOC3 pre-qualification P.5)."""

from sqlalchemy import JSON, Column, Index, Integer, String, Table

from amber.core.store.schema import UtcDateTime, metadata

prequal_criteria_set = Table(
    "prequal_criteria_set",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("criteria_set_id", String, primary_key=True),
    Column("package_id", String, nullable=False),
    Column("version", Integer, nullable=False),
    Column("result_id", String, nullable=False),
    Column("state", String, nullable=False),
    Column("hash", String),
    Column("frozen_at", UtcDateTime()),
    Column("first_vendor_read_at", UtcDateTime()),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
    Index(None, "scope_id", "package_id", "state", "version"),
)


def _records(name: str, key: str = "record_id") -> Table:
    return Table(
        name,
        metadata,
        Column("scope_id", String, primary_key=True),
        Column("result_id", String, primary_key=True),
        Column(key, String, primary_key=True),
        Column("company_id", String),
        Column("record", JSON, nullable=False),
        Column("created_at", UtcDateTime(), nullable=False),
    )


prequal_criterion = _records("prequal_criterion", "criterion_id")
prequal_vendor_evidence_record = _records("prequal_vendor_evidence_record")
prequal_coi_policy_line = _records("prequal_coi_policy_line")
prequal_safety_year = _records("prequal_safety_year")
prequal_emr_record = _records("prequal_emr_record")
prequal_surety_letter = _records("prequal_surety_letter")
prequal_financial_statement = _records("prequal_financial_statement")
prequal_licence_record = _records("prequal_licence_record")
prequal_registry_hit = _records("prequal_registry_hit")
prequal_prepass = Table(
    "prequal_prepass",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("document_version_hash", String, primary_key=True),
    Column("prepass_version", String, primary_key=True),
    Column("result_id", String, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
)
prequal_vendor_screen = Table(
    "prequal_vendor_screen",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("company_id", String, primary_key=True),
    Column("facts_ref", String, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
)
TABLES = (
    prequal_criteria_set,
    prequal_criterion,
    prequal_vendor_evidence_record,
    prequal_coi_policy_line,
    prequal_safety_year,
    prequal_emr_record,
    prequal_surety_letter,
    prequal_financial_statement,
    prequal_licence_record,
    prequal_registry_hit,
    prequal_prepass,
    prequal_vendor_screen,
)
