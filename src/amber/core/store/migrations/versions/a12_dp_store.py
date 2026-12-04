"""Private deployment store (A12, DOC3-private_deployment §P.5, §P.12): `egress_log.channel` and
the `schema_deployment` tables.

`channel` is a plain ADD COLUMN (no batch rebuild), which keeps the baseline's append-only
triggers on egress_log.
"""

import sqlalchemy as sa
from alembic import op

revision = "a12_dp_store"
down_revision = "a10_rv_store"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("egress_log", sa.Column("channel", sa.String(), nullable=True))
    op.create_table(
        "security_event",
        sa.Column("event_id", sa.String(), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rule_id", sa.String(), nullable=False),
        sa.Column("caller", sa.String(), nullable=False),
        sa.Column("severity", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=True),
        sa.Column("payload_hash", sa.String(), nullable=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("cleared_by", sa.String(), nullable=True),
        sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("event_id", name=op.f("pk_security_event")),
    )
    op.create_index(op.f("ix_security_event_state_rule_id"), "security_event", ["state", "rule_id"])
    op.create_table(
        "deployment_profile",
        sa.Column("profile_hash", sa.String(), nullable=False),
        sa.Column("profile_id", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("allowlist", sa.JSON(), nullable=False),
        sa.Column("model_registry", sa.JSON(), nullable=False),
        sa.Column("class_policy", sa.JSON(), nullable=False),
        sa.Column("web_mode", sa.String(), nullable=False),
        sa.Column("approved_by", sa.String(), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decision_ref", sa.String(), nullable=False),
        sa.Column("loaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("profile_hash", name=op.f("pk_deployment_profile")),
    )
    op.create_index(
        op.f("ix_deployment_profile_profile_id_version"),
        "deployment_profile",
        ["profile_id", "version"],
    )
    op.create_table(
        "hardware_profile",
        sa.Column("hw_id", sa.String(), nullable=False),
        sa.Column("os", sa.String(), nullable=False),
        sa.Column("os_build", sa.String(), nullable=True),
        sa.Column("gpu_name", sa.String(), nullable=True),
        sa.Column("vram_total_mb", sa.Integer(), nullable=True),
        sa.Column("driver_version", sa.String(), nullable=True),
        sa.Column("cuda_version", sa.String(), nullable=True),
        sa.Column("cpu", sa.String(), nullable=False),
        sa.Column("ram_gb", sa.Integer(), nullable=False),
        sa.Column("runtime", sa.String(), nullable=False),
        sa.Column("docker_version", sa.String(), nullable=True),
        sa.Column("notes", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("hw_id", name=op.f("pk_hardware_profile")),
    )
    op.create_table(
        "smoke_test_result",
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("protocol_hash", sa.String(), nullable=False),
        sa.Column("candidate_id", sa.String(), nullable=False),
        sa.Column("variant", sa.String(), nullable=False),
        sa.Column("repeat", sa.Integer(), nullable=False),
        sa.Column("hw_id", sa.String(), nullable=False),
        sa.Column("case_id", sa.String(), nullable=False),
        sa.Column("case_answerable", sa.Boolean(), nullable=False),
        sa.Column("field_scores", sa.JSON(), nullable=False),
        sa.Column("json_valid_first", sa.Boolean(), nullable=False),
        sa.Column("json_valid_after_repair", sa.Boolean(), nullable=True),
        sa.Column("verifier_pass_claims", sa.Integer(), nullable=False),
        sa.Column("claims_total", sa.Integer(), nullable=False),
        sa.Column("abstained", sa.Boolean(), nullable=False),
        sa.Column("dangerous_error", sa.Boolean(), nullable=False),
        sa.Column("latency_ms_step1", sa.Integer(), nullable=False),
        sa.Column("latency_ms_step2", sa.Integer(), nullable=True),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("tokens_per_s", sa.Float(), nullable=False),
        sa.Column("vram_peak_mb", sa.Integer(), nullable=True),
        sa.Column("ctx_tokens", sa.Integer(), nullable=False),
        sa.Column("chat_format", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("result_id", name=op.f("pk_smoke_test_result")),
    )
    op.create_index(
        op.f("ix_smoke_test_result_protocol_hash_candidate_id"),
        "smoke_test_result",
        ["protocol_hash", "candidate_id"],
    )
    op.create_table(
        "parity_report",
        sa.Column("report_id", sa.String(), nullable=False),
        sa.Column("comparison_kind", sa.String(), nullable=False),
        sa.Column("baseline_eval_run_id", sa.String(), nullable=True),
        sa.Column("candidate_eval_run_id", sa.String(), nullable=True),
        sa.Column("case_set_hash", sa.String(), nullable=False),
        sa.Column("baseline_profile_hash", sa.String(), nullable=False),
        sa.Column("candidate_profile_hash", sa.String(), nullable=False),
        sa.Column("baseline_models", sa.JSON(), nullable=False),
        sa.Column("candidate_models", sa.JSON(), nullable=False),
        sa.Column("hw_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rows", sa.JSON(), nullable=False),
        sa.Column("pd20_fired", sa.Boolean(), nullable=False),
        sa.Column("pd20_specialists", sa.JSON(), nullable=False),
        sa.Column("disclosure_text", sa.String(), nullable=False),
        sa.Column("report_sha256", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("report_id", name=op.f("pk_parity_report")),
        sa.UniqueConstraint("report_sha256", name=op.f("uq_parity_report_report_sha256")),
    )
    op.create_table(
        "capture_summary",
        sa.Column("capture_id", sa.String(), nullable=False),
        sa.Column("host_os", sa.String(), nullable=False),
        sa.Column("tool", sa.String(), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("interfaces", sa.JSON(), nullable=False),
        sa.Column("filter", sa.String(), nullable=False),
        sa.Column("compose_cidrs", sa.JSON(), nullable=False),
        sa.Column("non_local_packets", sa.Integer(), nullable=False),
        sa.Column("host_background_packets", sa.Integer(), nullable=False),
        sa.Column("edge_drop_counter", sa.Integer(), nullable=True),
        sa.Column("file_sha256", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("capture_id", name=op.f("pk_capture_summary")),
    )


def downgrade() -> None:
    written = (
        op.get_bind()
        .execute(sa.text("SELECT COUNT(*) FROM egress_log WHERE channel IS NOT NULL"))
        .scalar_one()
    )
    if written:
        raise RuntimeError(
            f"refusing to downgrade a12_dp_store: {written} egress_log rows carry a channel, and "
            "dropping the column would change their stored form (the hash chain covers it)"
        )
    op.drop_table("capture_summary")
    op.drop_table("parity_report")
    op.drop_index(
        op.f("ix_smoke_test_result_protocol_hash_candidate_id"), table_name="smoke_test_result"
    )
    op.drop_table("smoke_test_result")
    op.drop_table("hardware_profile")
    op.drop_index(op.f("ix_deployment_profile_profile_id_version"), table_name="deployment_profile")
    op.drop_table("deployment_profile")
    op.drop_index(op.f("ix_security_event_state_rule_id"), table_name="security_event")
    op.drop_table("security_event")
    op.drop_column("egress_log", "channel")
