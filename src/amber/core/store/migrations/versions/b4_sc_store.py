"""Create the scoped compliance store tables."""

import sqlalchemy as sa
from alembic import op

revision = "b4_sc_store"
down_revision = "b6_bl_store"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "compliance_requirement_set",
        sa.Column("scope_id", sa.String(), nullable=False),
        sa.Column("requirement_set_id", sa.String(), nullable=False),
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("source_doc_hashes", sa.JSON(), nullable=False),
        sa.Column("precedence_hash", sa.String(), nullable=False),
        sa.Column("dictionary_version", sa.String(), nullable=False),
        sa.Column("rule_pack_version", sa.String(), nullable=False),
        sa.Column("equipment_class", sa.String(), nullable=False),
        sa.Column("item_id", sa.String(), nullable=True),
        sa.Column("freshness", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint(
            "scope_id",
            "requirement_set_id",
            name=op.f("pk_compliance_requirement_set"),
        ),
    )

    op.create_table(
        "compliance_requirement",
        sa.Column("scope_id", sa.String(), nullable=False),
        sa.Column("requirement_set_id", sa.String(), nullable=False),
        sa.Column("requirement_id", sa.String(), nullable=False),
        sa.Column("finding_id", sa.String(), nullable=True),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("safety_class", sa.Boolean(), nullable=False),
        sa.Column("must_check", sa.Boolean(), nullable=False),
        sa.Column("parameter", sa.String(), nullable=False),
        sa.Column("section", sa.String(), nullable=False),
        sa.Column("article", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint(
            "scope_id",
            "requirement_set_id",
            "requirement_id",
            name=op.f("pk_compliance_requirement"),
        ),
    )
    op.create_index(
        op.f("ix_compliance_requirement_requirement_set_id_parameter"),
        "compliance_requirement",
        ["requirement_set_id", "parameter"],
    )

    op.create_table(
        "compliance_claim",
        sa.Column("scope_id", sa.String(), nullable=False),
        sa.Column("claim_id", sa.String(), nullable=False),
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("document_id", sa.String(), nullable=False),
        sa.Column("document_version_hash", sa.String(), nullable=False),
        sa.Column("finding_id", sa.String(), nullable=True),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("admissible", sa.Boolean(), nullable=False),
        sa.Column("unverified", sa.Boolean(), nullable=False),
        sa.Column("agreement", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "claim_id", name=op.f("pk_compliance_claim")),
    )
    op.create_index(
        op.f("ix_compliance_claim_result_id"),
        "compliance_claim",
        ["result_id"],
    )
    op.create_index(
        op.f("ix_compliance_claim_document_id"),
        "compliance_claim",
        ["document_id"],
    )

    op.create_table(
        "compliance_declaration",
        sa.Column("scope_id", sa.String(), nullable=False),
        sa.Column("declaration_id", sa.String(), nullable=False),
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("document_id", sa.String(), nullable=False),
        sa.Column("mapping_basis", sa.String(), nullable=False),
        sa.Column("requirement_ids", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint(
            "scope_id",
            "declaration_id",
            name=op.f("pk_compliance_declaration"),
        ),
    )


def downgrade() -> None:
    op.drop_table("compliance_declaration")
    op.drop_index(op.f("ix_compliance_claim_document_id"), table_name="compliance_claim")
    op.drop_index(op.f("ix_compliance_claim_result_id"), table_name="compliance_claim")
    op.drop_table("compliance_claim")
    op.drop_index(
        op.f("ix_compliance_requirement_requirement_set_id_parameter"),
        table_name="compliance_requirement",
    )
    op.drop_table("compliance_requirement")
    op.drop_table("compliance_requirement_set")
