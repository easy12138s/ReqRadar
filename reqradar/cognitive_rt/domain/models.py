"""分析 v1.3 领域 ORM 模型（cognitive-rt 归属，public schema）。

与 `reqradar.kernel.models` 共用同一个 `Base`；通过应用启动/迁移/测试导入注册。
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from reqradar.kernel.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


class Conversation(Base):
    __tablename__ = "conversation"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="OPEN", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("session_id", name="uq_conversation_session"),
        CheckConstraint("status IN ('OPEN','CLOSING','CLOSED')", name="ck_conversation_status"),
    )


class Message(Base):
    __tablename__ = "message"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversation.id", ondelete="CASCADE"), nullable=False, index=True
    )
    session_id: Mapped[UUID] = mapped_column(nullable=False, index=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    message_type: Mapped[str] = mapped_column(String(32), default="TEXT", nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    payload_schema_version: Mapped[str] = mapped_column(String(16), default="v1", nullable=False)
    operation_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    run_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    artifact_refs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="DONE", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (
        UniqueConstraint("conversation_id", "sequence", name="uq_message_conversation_sequence"),
        CheckConstraint(
            "message_type IN ('TEXT','RUN_STATUS','TOOL_CALL','TOOL_RESULT','ARTIFACT_CREATED',"
            "'ARTIFACT_DIFF','VALIDATION_RESULT','KNOWLEDGE_SUGGESTION','KNOWLEDGE_NOMINATION',"
            "'ACTION_REQUEST','USAGE_SUMMARY','SESSION_STATUS')",
            name="ck_message_type",
        ),
    )


class SessionInput(Base):
    __tablename__ = "session_input"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False, index=True
    )
    message_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    run_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    input_type: Mapped[str] = mapped_column(String(32), default="supplement", nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    structured_data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class Run(Base):
    __tablename__ = "run"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False, index=True
    )
    conversation_id: Mapped[UUID | None] = mapped_column(nullable=True)
    project_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    run_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="PENDING", nullable=False)
    triggered_by_message_id: Mapped[UUID | None] = mapped_column(nullable=True)
    input_snapshot_id: Mapped[UUID | None] = mapped_column(nullable=True)
    profile_snapshot_id: Mapped[UUID | None] = mapped_column(nullable=True)
    result_artifact_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    termination_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    budget: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    profile_snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    rounds_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tool_calls_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    schema_version: Mapped[str] = mapped_column(String(16), default="v1", nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "run_type IN ('FULL_ANALYSIS','INCREMENTAL_EXPLORATION','LOCAL_VALIDATION','PLAN_GENERATION')",
            name="ck_run_type",
        ),
        CheckConstraint(
            "status IN ('PENDING','RUNNING','WAITING_USER','SUCCESS','PARTIAL','FAILED','CANCELLED')",
            name="ck_run_status",
        ),
        Index(
            "uq_run_active_session",
            "session_id",
            unique=True,
            sqlite_where=text("status IN ('PENDING','RUNNING','WAITING_USER')"),
            postgresql_where=text("status IN ('PENDING','RUNNING','WAITING_USER')"),
        ),
        Index("ix_run_session_created", "session_id", "created_at"),
    )


class RunInputSnapshot(Base):
    __tablename__ = "run_input_snapshot"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("run.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    session_id: Mapped[UUID] = mapped_column(nullable=False)
    cognition_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    project_wiki_snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    session_wiki_snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    evidence_refs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    artifact_revision_refs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class RunCheckpoint(Base):
    __tablename__ = "run_checkpoint"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("run.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    stage: Mapped[str] = mapped_column(String(64), default="loop", nullable=False)
    state: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    frozen_versions: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    wiki_revision: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (UniqueConstraint("run_id", "version", name="uq_run_checkpoint_version"),)


class RunResult(Base):
    __tablename__ = "run_result"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("run.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    schema_version: Mapped[str] = mapped_column(String(16), default="v1", nullable=False)
    content: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class ToolExecution(Base):
    __tablename__ = "tool_execution"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    run_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    session_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    tool_name: Mapped[str] = mapped_column(String(128), nullable=False)
    tool_tier: Mapped[str] = mapped_column(String(16), default="Read", nullable=False)
    arguments: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    output_ref: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    output_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    summary_meta: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="success", nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class Artifact(Base):
    __tablename__ = "artifact"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False, index=True
    )
    artifact_type: Mapped[str] = mapped_column(String(16), nullable=False)
    current_revision_id: Mapped[UUID | None] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (
        CheckConstraint("artifact_type IN ('REPORT','PLAN')", name="ck_artifact_type"),
    )


class ArtifactRevision(Base):
    __tablename__ = "artifact_revision"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    artifact_id: Mapped[UUID] = mapped_column(
        ForeignKey("artifact.id", ondelete="CASCADE"), nullable=False, index=True
    )
    session_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_revision_id: Mapped[UUID | None] = mapped_column(nullable=True)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict, nullable=False)
    source_run_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    source_type: Mapped[str] = mapped_column(String(32), default="agent", nullable=False)
    validation_status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False)
    quality_status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), default="v1", nullable=False)
    template_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    template_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    run_result_id: Mapped[UUID | None] = mapped_column(nullable=True)
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("artifact_id", "revision_no", name="uq_artifact_revision_no"),
        CheckConstraint("revision_no >= 1", name="ck_artifact_revision_positive"),
    )


class QualityCheck(Base):
    __tablename__ = "quality_check"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    revision_id: Mapped[UUID] = mapped_column(
        ForeignKey("artifact_revision.id", ondelete="CASCADE"), nullable=False, index=True
    )
    layer: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    findings: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    input_snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    output_snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    model_meta: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (
        CheckConstraint("layer IN ('DETERMINISTIC','SEMANTIC')", name="ck_quality_layer"),
        CheckConstraint("status IN ('PASS','WARN','FAIL')", name="ck_quality_status"),
    )


class QualityOverride(Base):
    __tablename__ = "quality_override"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    revision_id: Mapped[UUID] = mapped_column(nullable=False, index=True)
    quality_check_id: Mapped[UUID | None] = mapped_column(nullable=True)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    original_status: Mapped[str] = mapped_column(String(16), nullable=False)
    overridden_status: Mapped[str] = mapped_column(String(16), default="OVERRIDDEN", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class Finalization(Base):
    __tablename__ = "finalization"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="PENDING", nullable=False)
    operation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_finalization_idem"),
        CheckConstraint(
            "status IN ('PENDING','RUNNING','SUCCEEDED','FAILED')", name="ck_finalization_status"
        ),
    )


class FinalizationStage(Base):
    __tablename__ = "finalization_stage"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    finalization_id: Mapped[UUID] = mapped_column(
        ForeignKey("finalization.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="PENDING", nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    output: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    __table_args__ = (UniqueConstraint("finalization_id", "stage", name="uq_finalization_stage"),)


class Notification(Base):
    __tablename__ = "notification"

    notification_id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    recipient_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    project_id: Mapped[UUID | None] = mapped_column(nullable=True)
    session_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    run_id: Mapped[UUID | None] = mapped_column(nullable=True)
    notification_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    action_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_notification_recipient_created", "recipient_user_id", "created_at"),)


class IdempotencyKey(Base):
    __tablename__ = "idempotency_key"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    scope: Mapped[str] = mapped_column(String(64), nullable=False)
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_ref: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="completed", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (UniqueConstraint("scope", "key", name="uq_idempotency_scope_key"),)


class AnalysisAuditLog(Base):
    __tablename__ = "analysis_audit_log"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    session_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    result: Mapped[str] = mapped_column(String(16), default="success", nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    context: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class ProjectCognitionVersion(Base):
    __tablename__ = "project_cognition_version"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(nullable=False, index=True)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    source_nomination_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approval_batch_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    build_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (UniqueConstraint("project_id", "version_no", name="uq_project_cognition_version"),)


__all__ = [
    "AnalysisAuditLog",
    "Artifact",
    "ArtifactRevision",
    "Conversation",
    "Finalization",
    "FinalizationStage",
    "IdempotencyKey",
    "Message",
    "Notification",
    "ProjectCognitionVersion",
    "QualityCheck",
    "QualityOverride",
    "Run",
    "RunCheckpoint",
    "RunInputSnapshot",
    "RunResult",
    "SessionInput",
    "ToolExecution",
]
