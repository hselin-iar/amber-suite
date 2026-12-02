"""Scoped compliance tables on shared MetaData (DOC3-spec_submittal_compliance §P.5)."""

from __future__ import annotations

from sqlalchemy import JSON, Boolean, Column, Float, Index, String, Table

from amber.core.store.schema import UtcDateTime, metadata

__all__ = [
    "compliance_claim",
    "compliance_declaration",
    "compliance_requirement",
    "compliance_requirement_set",
]

compliance_requirement_set = Table(
    "compliance_requirement_set",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("requirement_set_id", String, primary_key=True),
    Column("result_id", String, nullable=False),
    Column("source_doc_hashes", JSON, nullable=False),
    Column("precedence_hash", String, nullable=False),
    Column("dictionary_version", String, nullable=False),
    Column("rule_pack_version", String, nullable=False),
    Column("equipment_class", String, nullable=False),
    Column("item_id", String, nullable=True),
    Column("freshness", String, nullable=False),
    Column("created_at", UtcDateTime(), nullable=False),
)

compliance_requirement = Table(
    "compliance_requirement",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("requirement_set_id", String, primary_key=True),
    Column("requirement_id", String, primary_key=True),
    Column("finding_id", String, nullable=True),
    Column("record", JSON, nullable=False),
    Column("status", String, nullable=False),
    Column("safety_class", Boolean, nullable=False),
    Column("must_check", Boolean, nullable=False),
    Column("parameter", String, nullable=False),
    Column("section", String, nullable=False),
    Column("article", String, nullable=False),
    Index(None, "requirement_set_id", "parameter"),
)

compliance_claim = Table(
    "compliance_claim",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("claim_id", String, primary_key=True),
    Column("result_id", String, nullable=False),
    Column("document_id", String, nullable=False),
    Column("document_version_hash", String, nullable=False),
    Column("finding_id", String, nullable=True),
    Column("record", JSON, nullable=False),
    Column("admissible", Boolean, nullable=False),
    Column("unverified", Boolean, nullable=False),
    Column("agreement", Float, nullable=False),
    Index(None, "result_id"),
    Index(None, "document_id"),
)

compliance_declaration = Table(
    "compliance_declaration",
    metadata,
    Column("scope_id", String, primary_key=True),
    Column("declaration_id", String, primary_key=True),
    Column("result_id", String, nullable=False),
    Column("document_id", String, nullable=False),
    Column("mapping_basis", String, nullable=False),
    Column("requirement_ids", JSON, nullable=False),
)
