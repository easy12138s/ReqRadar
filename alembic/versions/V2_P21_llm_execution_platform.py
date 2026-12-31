"""llm execution platform: provider/model/agent records, run/call tracking, snapshots

Revision ID: e8f9a0b1c2d3
Revises: d7e8f9a0b1c2
Create Date: 2026-12-30
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op  # type: ignore[attr-defined]

revision: str = "e8f9a0b1c2d3"
down_revision: Union[str, None] = "d7e8f9a0b1c2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _ts(name: str):
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("CURRENT_TIMESTAMP"),
        nullable=False,
    )


def upgrade() -> None:
    op.drop_table("llm_call_logs")

    op.create_table(
        "llm_provider",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("key", sa.String(length=64), nullable=False, unique=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("protocol", sa.String(length=32), nullable=False, server_default="openai_compatible"),
        sa.Column("base_url", sa.String(length=1000), nullable=False),
        sa.Column("credentials_encrypted", sa.JSON(), nullable=True),
        sa.Column("headers_encrypted", sa.JSON(), nullable=True),
        sa.Column("proxy_encrypted", sa.JSON(), nullable=True),
        sa.Column("api_key_last4", sa.String(length=8), nullable=True),
        sa.Column("delete_state", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint(
            "delete_state IN ('active', 'disabled', 'soft_deleted', 'purged')",
            name="ck_llm_provider_delete_state",
        ),
    )

    op.create_table(
        "llm_model",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("key", sa.String(length=100), nullable=False, unique=True),
        sa.Column(
            "provider_id",
            sa.Uuid(),
            sa.ForeignKey("llm_provider.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("model_id", sa.String(length=200), nullable=False),
        sa.Column("capabilities", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("default_params", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("delete_state", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint(
            "delete_state IN ('active', 'disabled', 'soft_deleted', 'purged')",
            name="ck_llm_model_delete_state",
        ),
    )
    op.create_index("ix_llm_model_provider_id", "llm_model", ["provider_id"])
    op.create_index("ix_llm_model_provider_model", "llm_model", ["provider_id", "model_id"])

    op.create_table(
        "llm_pricing_snapshot",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "model_id",
            sa.Uuid(),
            sa.ForeignKey("llm_model.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("input_price_per_1k", sa.Float(), nullable=True),
        sa.Column("output_price_per_1k", sa.Float(), nullable=True),
        sa.Column("cached_input_price_per_1k", sa.Float(), nullable=True),
        sa.Column("reasoning_price_per_1k", sa.Float(), nullable=True),
        sa.Column("is_free", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
        _ts("created_at"),
    )
    op.create_index("ix_llm_pricing_snapshot_model_id", "llm_pricing_snapshot", ["model_id"])
    op.create_index(
        "ix_llm_pricing_model_effective", "llm_pricing_snapshot", ["model_id", "effective_from"]
    )

    op.create_table(
        "agent_profile",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("key", sa.String(length=64), nullable=False, unique=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "primary_model_id",
            sa.Uuid(),
            sa.ForeignKey("llm_model.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "fallback_model_id",
            sa.Uuid(),
            sa.ForeignKey("llm_model.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("params", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("budget", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("timeout_ms", sa.Integer(), nullable=True),
        sa.Column("retry_policy", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        sa.Column("updated_by", sa.String(length=128), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )

    op.create_table(
        "agent",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("key", sa.String(length=64), nullable=False, unique=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("role", sa.String(length=64), nullable=True),
        sa.Column("system_prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "profile_id",
            sa.Uuid(),
            sa.ForeignKey("agent_profile.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("context_config", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("tools", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("tools_mode", sa.String(length=16), nullable=False, server_default="intersect"),
        sa.Column("run_params", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("output_constraints", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("allowed_override_fields", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        sa.Column("updated_by", sa.String(length=128), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )

    op.create_table(
        "config_version",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("target_key", sa.String(length=64), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("full_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("diff_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("change_summary", sa.String(length=255), nullable=True),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        _ts("created_at"),
        sa.UniqueConstraint(
            "target_type", "target_id", "version", name="uq_config_version_target_version"
        ),
        sa.CheckConstraint("target_type IN ('agent', 'agent_profile')", name="ck_config_version_type"),
    )
    op.create_index("ix_config_version_target", "config_version", ["target_type", "target_id"])

    op.create_table(
        "execution_snapshot",
        sa.Column("snapshot_id", sa.Uuid(), primary_key=True),
        sa.Column("snapshot_type", sa.String(length=16), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("call_id", sa.Uuid(), nullable=True),
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.Column("agent_key", sa.String(length=64), nullable=True),
        sa.Column("agent_version", sa.Integer(), nullable=True),
        sa.Column("profile_id", sa.Uuid(), nullable=True),
        sa.Column("profile_version", sa.Integer(), nullable=True),
        sa.Column("provider_id", sa.Uuid(), nullable=True),
        sa.Column("model_id", sa.Uuid(), nullable=True),
        sa.Column("model_config_hash", sa.String(length=64), nullable=False),
        sa.Column("effective_params", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("degraded_params", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("config_resolution_trace", sa.JSON(), nullable=False, server_default="{}"),
        _ts("created_at"),
        sa.CheckConstraint("snapshot_type IN ('run', 'call')", name="ck_execution_snapshot_type"),
    )
    op.create_index("ix_execution_snapshot_run_id", "execution_snapshot", ["run_id"])
    op.create_index("ix_execution_snapshot_call_id", "execution_snapshot", ["call_id"])

    op.create_table(
        "analysis_run_record",
        sa.Column("run_id", sa.Uuid(), primary_key=True),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("task_type", sa.String(length=32), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("requirement_id", sa.Uuid(), nullable=True),
        sa.Column("triggered_by", sa.String(length=128), nullable=True),
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.Column("agent_key", sa.String(length=64), nullable=True),
        sa.Column("agent_version", sa.Integer(), nullable=True),
        sa.Column("profile_id", sa.Uuid(), nullable=True),
        sa.Column("profile_version", sa.Integer(), nullable=True),
        sa.Column("run_snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("primary_model_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="running"),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("call_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("fallback_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("usage", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("cost_total", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("report_ref", sa.JSON(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint(
            "task_type IN ('requirement_analysis', 'report_generation', 'capability_test', 'connection_test')",
            name="ck_analysis_run_task_type",
        ),
    )
    op.create_index(
        "ix_analysis_run_project_created", "analysis_run_record", ["project_id", "created_at"]
    )
    op.create_index("ix_analysis_run_session_id", "analysis_run_record", ["session_id"])

    op.create_table(
        "llm_call_record",
        sa.Column("call_id", sa.Uuid(), primary_key=True),
        sa.Column(
            "run_id",
            sa.Uuid(),
            sa.ForeignKey("analysis_run_record.run_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("task_type", sa.String(length=32), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("step_index", sa.Integer(), nullable=True),
        sa.Column("attempt_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("retry_of_call_id", sa.Uuid(), nullable=True),
        sa.Column("fallback_of_call_id", sa.Uuid(), nullable=True),
        sa.Column("call_snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.Column("agent_key", sa.String(length=64), nullable=True),
        sa.Column("agent_version", sa.Integer(), nullable=True),
        sa.Column("profile_id", sa.Uuid(), nullable=True),
        sa.Column("profile_version", sa.Integer(), nullable=True),
        sa.Column("provider_id", sa.Uuid(), nullable=True),
        sa.Column("model_id", sa.Uuid(), nullable=True),
        sa.Column("requested_model_id", sa.String(length=200), nullable=False),
        sa.Column("actual_model_id", sa.String(length=200), nullable=True),
        sa.Column("adapter_protocol", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="success"),
        sa.Column("error_type", sa.String(length=32), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("provider_request_id", sa.String(length=128), nullable=True),
        sa.Column("usage", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("cache", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("io_meta", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("ttft_ms", sa.Integer(), nullable=True),
        sa.Column("ttft_source", sa.String(length=32), nullable=True),
        sa.Column("degraded_params", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("fallback_used", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("fallback_reason", sa.String(length=200), nullable=True),
        sa.Column("pricing_snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("cost_source", sa.String(length=32), nullable=False, server_default="estimated"),
        sa.Column("currency", sa.String(length=8), nullable=True),
        sa.Column("input_cost", sa.Float(), nullable=True),
        sa.Column("output_cost", sa.Float(), nullable=True),
        sa.Column("cached_input_cost", sa.Float(), nullable=True),
        sa.Column("reasoning_cost", sa.Float(), nullable=True),
        sa.Column("total_cost", sa.Float(), nullable=True),
        sa.Column("cost_reason", sa.String(length=200), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        _ts("created_at"),
    )
    op.create_index("ix_llm_call_record_run_id", "llm_call_record", ["run_id"])
    op.create_index("ix_llm_call_record_created_at", "llm_call_record", ["created_at"])
    op.create_index(
        "ix_llm_call_record_provider_model", "llm_call_record", ["provider_id", "actual_model_id"]
    )

    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            """
            CREATE OR REPLACE FUNCTION reqradar_llm_reject_mutation() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'append-only table cannot be modified: %', TG_TABLE_NAME;
            END;
            $$ LANGUAGE plpgsql;
            """
        )
        for table in ("llm_call_record", "execution_snapshot"):
            op.execute(
                f"CREATE TRIGGER trg_{table}_append_only "
                f"BEFORE UPDATE OR DELETE ON {table} "
                f"FOR EACH ROW EXECUTE FUNCTION reqradar_llm_reject_mutation();"
            )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        for table in ("llm_call_record", "execution_snapshot"):
            op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_append_only ON {table};")
        op.execute("DROP FUNCTION IF EXISTS reqradar_llm_reject_mutation();")

    op.drop_table("llm_call_record")
    op.drop_table("analysis_run_record")
    op.drop_table("execution_snapshot")
    op.drop_table("config_version")
    op.drop_table("agent")
    op.drop_table("agent_profile")
    op.drop_table("llm_pricing_snapshot")
    op.drop_table("llm_model")
    op.drop_table("llm_provider")

    op.create_table(
        "llm_call_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("analysis_tasks.id"), nullable=True),
        sa.Column("caller", sa.String(100), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("method", sa.String(50), nullable=False),
        sa.Column("prompt_chars", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completion_chars", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("success", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("tool_calls_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tool_names", sa.Text(), nullable=False, server_default=""),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
