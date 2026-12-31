"""analysis v1.3 domain tables, session columns, agent model_role and task types

Revision ID: a2b3c4d5e6f7
Revises: e8f9a0b1c2d3
Create Date: 2026-12-31
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op  # type: ignore[attr-defined]

revision: str = "a2b3c4d5e6f7"
down_revision: Union[str, None] = "e8f9a0b1c2d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _ts(name: str, nullable: bool = False):
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("CURRENT_TIMESTAMP"),
        nullable=nullable,
    )


def upgrade() -> None:
    # 改造既有表（全部可空/带默认，保持旧数据可迁移）
    op.add_column("agent", sa.Column("model_role", sa.String(length=32), nullable=True))
    for col in (
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("source_session_id", sa.Uuid(), nullable=True),
        sa.Column("source_artifact_revision_id", sa.Uuid(), nullable=True),
        sa.Column("initial_cognition_version", sa.Integer(), server_default="0", nullable=False),
        sa.Column("schema_version", sa.String(length=16), server_default="v1", nullable=False),
        sa.Column("reviewable_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finalization_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
    ):
        op.add_column("cognitive_sessions", col)
    for col in (
        sa.Column("memory_type", sa.String(length=16), server_default="FACT", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("supersedes", sa.String(length=64), nullable=True),
        sa.Column("conflicts_with", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("schema_version", sa.String(length=16), server_default="v1", nullable=False),
        sa.Column("source_session_id", sa.String(length=64), nullable=True),
        sa.Column("source_run_id", sa.String(length=64), nullable=True),
        sa.Column("created_by", sa.String(length=128), nullable=True),
    ):
        op.add_column("runtime_wiki_entries", col)

    op.create_table(
        "conversation",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("session_id", sa.Uuid(), sa.ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="OPEN"),
        _ts("created_at"),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("session_id", name="uq_conversation_session"),
        sa.CheckConstraint("status IN ('OPEN','CLOSING','CLOSED')", name="ck_conversation_status"),
    )
    op.create_index("ix_conversation_project_id", "conversation", ["project_id"])

    op.create_table(
        "message",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("conversation.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("message_type", sa.String(length=32), nullable=False, server_default="TEXT"),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("payload_schema_version", sa.String(length=16), nullable=False, server_default="v1"),
        sa.Column("operation_id", sa.String(length=128), nullable=True),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("artifact_refs", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="DONE"),
        _ts("created_at"),
        sa.UniqueConstraint("conversation_id", "sequence", name="uq_message_conversation_sequence"),
        sa.CheckConstraint(
            "message_type IN ('TEXT','RUN_STATUS','TOOL_CALL','TOOL_RESULT','ARTIFACT_CREATED',"
            "'ARTIFACT_DIFF','VALIDATION_RESULT','KNOWLEDGE_SUGGESTION','KNOWLEDGE_NOMINATION',"
            "'ACTION_REQUEST','USAGE_SUMMARY','SESSION_STATUS')",
            name="ck_message_type",
        ),
    )
    op.create_index("ix_message_conversation_id", "message", ["conversation_id"])
    op.create_index("ix_message_session_id", "message", ["session_id"])
    op.create_index("ix_message_operation_id", "message", ["operation_id"])
    op.create_index("ix_message_run_id", "message", ["run_id"])

    op.create_table(
        "session_input",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("session_id", sa.Uuid(), sa.ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=True),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("input_type", sa.String(length=32), nullable=False, server_default="supplement"),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("structured_data", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        _ts("created_at"),
    )
    op.create_index("ix_session_input_session_id", "session_input", ["session_id"])
    op.create_index("ix_session_input_message_id", "session_input", ["message_id"])
    op.create_index("ix_session_input_run_id", "session_input", ["run_id"])

    op.create_table(
        "run",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("session_id", sa.Uuid(), sa.ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("run_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="PENDING"),
        sa.Column("triggered_by_message_id", sa.Uuid(), nullable=True),
        sa.Column("input_snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("profile_snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("result_artifact_ids", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("termination_reason", sa.String(length=64), nullable=True),
        sa.Column("budget", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("profile_snapshot", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("rounds_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tool_calls_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("schema_version", sa.String(length=16), nullable=False, server_default="v1"),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        _ts("created_at"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        _ts("updated_at"),
        sa.CheckConstraint(
            "run_type IN ('FULL_ANALYSIS','INCREMENTAL_EXPLORATION','LOCAL_VALIDATION','PLAN_GENERATION')",
            name="ck_run_type",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING','RUNNING','WAITING_USER','SUCCESS','PARTIAL','FAILED','CANCELLED')",
            name="ck_run_status",
        ),
    )
    op.create_index("ix_run_session_id", "run", ["session_id"])
    op.create_index("ix_run_project_id", "run", ["project_id"])
    op.create_index("ix_run_session_created", "run", ["session_id", "created_at"])
    op.create_index(
        "uq_run_active_session",
        "run",
        ["session_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('PENDING','RUNNING','WAITING_USER')"),
        sqlite_where=sa.text("status IN ('PENDING','RUNNING','WAITING_USER')"),
    )

    op.create_table(
        "run_input_snapshot",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("run.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("cognition_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("project_wiki_snapshot", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("session_wiki_snapshot", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("evidence_refs", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("artifact_revision_refs", sa.JSON(), nullable=False, server_default="[]"),
        _ts("created_at"),
    )
    op.create_table(
        "run_checkpoint",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("run.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(length=64), nullable=False, server_default="loop"),
        sa.Column("state", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("frozen_versions", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("wiki_revision", sa.Integer(), nullable=False, server_default="0"),
        _ts("created_at"),
        sa.UniqueConstraint("run_id", "version", name="uq_run_checkpoint_version"),
    )
    op.create_index("ix_run_checkpoint_run_id", "run_checkpoint", ["run_id"])
    op.create_table(
        "run_result",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("run.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("schema_version", sa.String(length=16), nullable=False, server_default="v1"),
        sa.Column("content", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        _ts("created_at"),
    )
    op.create_table(
        "tool_execution",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("tool_name", sa.String(length=128), nullable=False),
        sa.Column("tool_tier", sa.String(length=16), nullable=False, server_default="Read"),
        sa.Column("arguments", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("output_ref", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("output_hash", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("summary_meta", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="success"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        _ts("created_at"),
    )
    op.create_index("ix_tool_execution_run_id", "tool_execution", ["run_id"])
    op.create_index("ix_tool_execution_session_id", "tool_execution", ["session_id"])
    op.create_table(
        "artifact",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("session_id", sa.Uuid(), sa.ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False),
        sa.Column("artifact_type", sa.String(length=16), nullable=False),
        sa.Column("current_revision_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ACTIVE"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint("artifact_type IN ('REPORT','PLAN')", name="ck_artifact_type"),
    )
    op.create_index("ix_artifact_session_id", "artifact", ["session_id"])
    op.create_table(
        "artifact_revision",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("artifact_id", sa.Uuid(), sa.ForeignKey("artifact.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("parent_revision_id", sa.Uuid(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("metadata", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("source_run_id", sa.Uuid(), nullable=True),
        sa.Column("source_type", sa.String(length=32), nullable=False, server_default="agent"),
        sa.Column("validation_status", sa.String(length=32), nullable=False, server_default="PENDING"),
        sa.Column("quality_status", sa.String(length=32), nullable=False, server_default="PENDING"),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        _ts("created_at"),
        sa.Column("schema_version", sa.String(length=16), nullable=False, server_default="v1"),
        sa.Column("template_key", sa.String(length=64), nullable=True),
        sa.Column("template_version", sa.String(length=32), nullable=True),
        sa.Column("run_result_id", sa.Uuid(), nullable=True),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("artifact_id", "revision_no", name="uq_artifact_revision_no"),
        sa.CheckConstraint("revision_no >= 1", name="ck_artifact_revision_positive"),
    )
    op.create_index("ix_artifact_revision_artifact_id", "artifact_revision", ["artifact_id"])
    op.create_index("ix_artifact_revision_session_id", "artifact_revision", ["session_id"])
    op.create_index("ix_artifact_revision_source_run_id", "artifact_revision", ["source_run_id"])
    op.create_table(
        "quality_check",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("revision_id", sa.Uuid(), sa.ForeignKey("artifact_revision.id", ondelete="CASCADE"), nullable=False),
        sa.Column("layer", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("findings", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("input_snapshot", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("output_snapshot", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("model_meta", sa.JSON(), nullable=False, server_default="{}"),
        _ts("created_at"),
        sa.CheckConstraint("layer IN ('DETERMINISTIC','SEMANTIC')", name="ck_quality_layer"),
        sa.CheckConstraint("status IN ('PASS','WARN','FAIL')", name="ck_quality_status"),
    )
    op.create_index("ix_quality_check_revision_id", "quality_check", ["revision_id"])
    op.create_table(
        "quality_override",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("revision_id", sa.Uuid(), nullable=False),
        sa.Column("quality_check_id", sa.Uuid(), nullable=True),
        sa.Column("actor", sa.String(length=128), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("original_status", sa.String(length=16), nullable=False),
        sa.Column("overridden_status", sa.String(length=16), nullable=False, server_default="OVERRIDDEN"),
        _ts("created_at"),
    )
    op.create_table(
        "finalization",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("session_id", sa.Uuid(), sa.ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="PENDING"),
        sa.Column("operation_id", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        _ts("created_at"),
        sa.UniqueConstraint("idempotency_key", name="uq_finalization_idem"),
        sa.CheckConstraint("status IN ('PENDING','RUNNING','SUCCEEDED','FAILED')", name="ck_finalization_status"),
    )
    op.create_index("ix_finalization_session_id", "finalization", ["session_id"])
    op.create_table(
        "finalization_stage",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("finalization_id", sa.Uuid(), sa.ForeignKey("finalization.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stage", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="PENDING"),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("output", sa.JSON(), nullable=False, server_default="{}"),
        sa.UniqueConstraint("finalization_id", "stage", name="uq_finalization_stage"),
    )
    op.create_index("ix_finalization_stage_finalization_id", "finalization_stage", ["finalization_id"])
    op.create_table(
        "notification",
        sa.Column("notification_id", sa.Uuid(), primary_key=True),
        sa.Column("recipient_user_id", sa.String(length=128), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("notification_type", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("action_required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        _ts("created_at"),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_notification_recipient_user_id", "notification", ["recipient_user_id"])
    op.create_index("ix_notification_session_id", "notification", ["session_id"])
    op.create_index("ix_notification_recipient_created", "notification", ["recipient_user_id", "created_at"])
    op.create_table(
        "idempotency_key",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("scope", sa.String(length=64), nullable=False),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("response_ref", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="completed"),
        _ts("created_at"),
        sa.UniqueConstraint("scope", "key", name="uq_idempotency_scope_key"),
    )
    op.create_table(
        "analysis_audit_log",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("actor", sa.String(length=128), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.String(length=128), nullable=False),
        sa.Column("result", sa.String(length=16), nullable=False, server_default="success"),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("context", sa.JSON(), nullable=False, server_default="{}"),
        _ts("created_at"),
    )
    op.create_index("ix_analysis_audit_log_project_id", "analysis_audit_log", ["project_id"])
    op.create_index("ix_analysis_audit_log_session_id", "analysis_audit_log", ["session_id"])
    op.create_table(
        "project_cognition_version",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("source_nomination_id", sa.String(length=128), nullable=True),
        sa.Column("approval_batch_id", sa.String(length=128), nullable=True),
        sa.Column("build_task_id", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ACTIVE"),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False, unique=True),
        _ts("created_at"),
        sa.UniqueConstraint("project_id", "version_no", name="uq_project_cognition_version"),
    )
    op.create_index("ix_project_cognition_version_project_id", "project_cognition_version", ["project_id"])

    # 任务角色别名迁移：旧 requirement_analysis → primary_analysis
    op.execute(
        "UPDATE agent SET role = 'primary_analysis', model_role = COALESCE(model_role, 'primary') "
        "WHERE role = 'requirement_analysis'"
    )


def downgrade() -> None:
    for table in (
        "project_cognition_version",
        "analysis_audit_log",
        "idempotency_key",
        "notification",
        "finalization_stage",
        "finalization",
        "quality_override",
        "quality_check",
        "artifact_revision",
        "artifact",
        "tool_execution",
        "run_result",
        "run_checkpoint",
        "run_input_snapshot",
        "run",
        "session_input",
        "message",
        "conversation",
    ):
        op.drop_table(table)
    for col in (
        "created_by",
        "source_run_id",
        "source_session_id",
        "schema_version",
        "conflicts_with",
        "supersedes",
        "expires_at",
        "memory_type",
    ):
        op.drop_column("runtime_wiki_entries", col)
    for col in (
        "cancelled_at",
        "completed_at",
        "finalization_started_at",
        "reviewable_at",
        "schema_version",
        "initial_cognition_version",
        "source_artifact_revision_id",
        "source_session_id",
        "title",
    ):
        op.drop_column("cognitive_sessions", col)
    op.drop_column("agent", "model_role")
