"""ORM 模型定义 — V1 搬迁 + V2 新增，SQLAlchemy 声明式映射。

V1 搬迁表（19 张）：
  users, revoked_tokens, user_configs, system_configs, projects, project_configs,
  requirement_documents, analysis_tasks, reports, uploaded_files, pending_changes,
  synonym_mappings, report_templates, report_versions, report_chats,
  mcp_access_keys, requirement_releases, mcp_tool_calls
  （llm_call_logs 已删除，由 llm_call_record 取代）

V2 新增核心表（14 张）：
  Batch 3: cognitive_sessions, events, checkpoints,
           evidence_records, evidence_relations, dimension_results
  Batch 2: raw_context, chunks, code_modules, git_commits,
           req_code_links, l3_knowledge, output_tasks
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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from reqradar.kernel.database import Base
from reqradar.kernel.enums import (
    ChangeStatus,
    DimensionStatus,
    EvidenceStatus,
    ReleaseStatus,
    SessionStatus,
    TaskStatus,
)


def utc_now() -> datetime:
    """返回当前 UTC 时间。"""
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# 基础表（Batch 1 — V1 搬迁 + C-06 DDL 适配）
# ---------------------------------------------------------------------------


class User(Base):
    """用户表 — V1 搬迁，V2 适配 UUID 主键。"""

    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)
    is_superuser: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    projects: Mapped[list[Project]] = relationship(back_populates="owner")
    analysis_tasks: Mapped[list[AnalysisTask]] = relationship(back_populates="user")
    configs: Mapped[list[UserConfig]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class Project(Base):
    """项目表 — V1 搬迁，V2 适配 UUID 主键。"""

    __tablename__ = "projects"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    repo_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)
    owner_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    source_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    source_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(20), server_default="creating", nullable=False)
    profile_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    indexed_revision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    index_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    default_template_id: Mapped[int | None] = mapped_column(
        ForeignKey("report_templates.id"), nullable=True
    )

    owner: Mapped[User | None] = relationship(back_populates="projects")
    analysis_tasks: Mapped[list[AnalysisTask]] = relationship(back_populates="project")
    configs: Mapped[list[ProjectConfig]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    default_template: Mapped[ReportTemplate | None] = relationship()
    raw_contexts: Mapped[list[RawContext]] = relationship(
        "RawContext", back_populates="project", cascade="all, delete-orphan"
    )
    chunks: Mapped[list[Chunk]] = relationship(
        "Chunk", back_populates="project", cascade="all, delete-orphan"
    )
    code_modules_list: Mapped[list[CodeModule]] = relationship(
        "CodeModule", back_populates="project", cascade="all, delete-orphan"
    )
    git_commits: Mapped[list[GitCommit]] = relationship(
        "GitCommit", back_populates="project", cascade="all, delete-orphan"
    )

    __table_args__ = (UniqueConstraint("name", "owner_id", name="uq_project_name_owner"),)


class ProjectSource(Base):
    """项目代码数据源 — 支持单项目配置多个仓库并固定分支/commit。"""

    __tablename__ = "project_sources"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_key: Mapped[str] = mapped_column(String(100), nullable=False)
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    location: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    branch: Mapped[str | None] = mapped_column(String(200), nullable=True)
    pinned_commit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    include_patterns: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    exclude_patterns: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    index_git: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)
    last_indexed_commit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_indexed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("project_id", "source_key", name="uq_project_sources_key"),
        CheckConstraint(
            "source_type IN ('git', 'local', 'upload')",
            name="ck_project_sources_type",
        ),
    )


class ProjectMember(Base):
    """项目成员关系表 — 项目级 RBAC 授权基础（owner/admin/pm/dev/viewer）。"""

    __tablename__ = "project_members"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(16), server_default="pm", default="pm", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_project_members_project_user"),
    )


class RevokedToken(Base):
    """JWT 吊销表。"""

    __tablename__ = "revoked_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    jti: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    revoked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )


class UserConfig(Base):
    """用户配置表。"""

    __tablename__ = "user_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    config_key: Mapped[str] = mapped_column(String(100), nullable=False)
    config_value: Mapped[str] = mapped_column(Text, nullable=False)
    value_type: Mapped[str] = mapped_column(String(20), server_default="string", nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="configs")

    __table_args__ = (UniqueConstraint("user_id", "config_key", name="uq_user_configs_user_key"),)


class SystemConfig(Base):
    """系统配置表。"""

    __tablename__ = "system_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    config_key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    config_value: Mapped[str] = mapped_column(Text, nullable=False)
    value_type: Mapped[str] = mapped_column(String(20), server_default="string", nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )


class ProjectConfig(Base):
    """项目配置表。"""

    __tablename__ = "project_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    config_key: Mapped[str] = mapped_column(String(100), nullable=False)
    config_value: Mapped[str] = mapped_column(Text, nullable=False)
    value_type: Mapped[str] = mapped_column(String(20), server_default="string", nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    project: Mapped[Project] = relationship(back_populates="configs")

    __table_args__ = (
        UniqueConstraint("project_id", "config_key", name="uq_project_configs_project_key"),
    )


class ReportTemplate(Base):
    """报告模板表。"""

    __tablename__ = "report_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    definition: Mapped[str] = mapped_column(Text, nullable=False)
    render_template: Mapped[str] = mapped_column(Text, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )


# ---------------------------------------------------------------------------
# V1 业务表（搬迁保留，适配 UUID 外键）
# ---------------------------------------------------------------------------


class RequirementDocument(Base):
    """需求文档表。"""

    __tablename__ = "requirement_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), nullable=False)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), server_default="", nullable=False)
    consolidated_text: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    source_files: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(32), server_default="ready", nullable=False)
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)
    release_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    project: Mapped[Project] = relationship(backref="requirement_documents")

    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "release_code",
            name="uq_requirement_document_project_release_code",
        ),
    )
    user: Mapped[User] = relationship(backref="requirement_documents")


class AnalysisTask(Base):
    """分析任务表。"""

    __tablename__ = "analysis_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), nullable=False)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    requirement_name: Mapped[str] = mapped_column(String(255), nullable=False)
    requirement_text: Mapped[str] = mapped_column(Text, nullable=False)
    requirement_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("requirement_documents.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(50), server_default=TaskStatus.PENDING, nullable=False
    )
    context_json: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    current_version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)
    depth: Mapped[str] = mapped_column(String(20), server_default="standard", nullable=False)
    template_id: Mapped[int | None] = mapped_column(
        ForeignKey("report_templates.id"), nullable=True
    )
    focus_areas: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_step: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    progress_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    project: Mapped[Project] = relationship(back_populates="analysis_tasks")
    user: Mapped[User] = relationship(back_populates="analysis_tasks")
    requirement_document: Mapped[RequirementDocument | None] = relationship(
        backref="analysis_tasks"
    )
    report: Mapped[Report | None] = relationship(back_populates="task", uselist=False)
    uploaded_files: Mapped[list[UploadedFile]] = relationship(back_populates="task")
    versions: Mapped[list[ReportVersion]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    chats: Mapped[list[ReportChat]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )


class Report(Base):
    """分析报告表。"""

    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("analysis_tasks.id"), unique=True, nullable=False
    )
    content_markdown: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    content_html: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    markdown_path: Mapped[str] = mapped_column(String(512), server_default="", nullable=False)
    html_path: Mapped[str] = mapped_column(String(512), server_default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    task: Mapped[AnalysisTask] = relationship(back_populates="report")


class UploadedFile(Base):
    """上传文件记录表。"""

    __tablename__ = "uploaded_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("analysis_tasks.id"), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    task: Mapped[AnalysisTask] = relationship(back_populates="uploaded_files")


class PendingChange(Base):
    """待审核变更表。"""

    __tablename__ = "pending_changes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    change_type: Mapped[str] = mapped_column(String(50), nullable=False)
    target_id: Mapped[str] = mapped_column(String(200), nullable=False)
    old_value: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    new_value: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    diff: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), server_default=ChangeStatus.PENDING, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class SynonymMapping(Base):
    """术语同义词映射表。"""

    __tablename__ = "synonym_mappings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[UUID | None] = mapped_column(ForeignKey("projects.id"), nullable=True)
    business_term: Mapped[str] = mapped_column(String(200), nullable=False)
    code_terms: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    priority: Mapped[int] = mapped_column(Integer, server_default="100", nullable=False)
    source: Mapped[str] = mapped_column(String(50), server_default="user", nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("project_id", "business_term", name="uq_synonym_project_term"),
    )


class ReportVersion(Base):
    """报告版本表。"""

    __tablename__ = "report_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("analysis_tasks.id"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)
    report_data: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    context_snapshot: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    content_markdown: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    content_html: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    markdown_path: Mapped[str] = mapped_column(String(512), server_default="", nullable=False)
    html_path: Mapped[str] = mapped_column(String(512), server_default="", nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(50), server_default="initial", nullable=False)
    trigger_description: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"), nullable=False)

    task: Mapped[AnalysisTask] = relationship(back_populates="versions")
    creator: Mapped[User] = relationship()


class ReportChat(Base):
    """报告对话记录表。"""

    __tablename__ = "report_chats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("analysis_tasks.id"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_refs: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    intent_type: Mapped[str] = mapped_column(String(50), server_default="other", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    task: Mapped[AnalysisTask] = relationship(back_populates="chats")


class LLMProvider(Base):
    """LLM Provider 配置（连接字段与加密凭据）。"""

    __tablename__ = "llm_provider"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    protocol: Mapped[str] = mapped_column(
        String(32), server_default="openai_compatible", nullable=False
    )
    base_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    credentials_encrypted: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    headers_encrypted: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    proxy_encrypted: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    api_key_last4: Mapped[str | None] = mapped_column(String(8), nullable=True)
    delete_state: Mapped[str] = mapped_column(
        String(20), server_default="active", default="active", nullable=False
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, server_default=text("true"), default=True, nullable=False
    )
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "delete_state IN ('active', 'disabled', 'soft_deleted', 'purged')",
            name="ck_llm_provider_delete_state",
        ),
    )


class LLMModel(Base):
    """LLM Model 声明（能力、默认参数；定价见 llm_pricing_snapshot）。"""

    __tablename__ = "llm_model"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    provider_id: Mapped[UUID] = mapped_column(
        ForeignKey("llm_provider.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    model_id: Mapped[str] = mapped_column(String(200), nullable=False)
    capabilities: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    default_params: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    delete_state: Mapped[str] = mapped_column(
        String(20), server_default="active", default="active", nullable=False
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, server_default=text("true"), default=True, nullable=False
    )
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    provider: Mapped[LLMProvider] = relationship()

    __table_args__ = (
        CheckConstraint(
            "delete_state IN ('active', 'disabled', 'soft_deleted', 'purged')",
            name="ck_llm_model_delete_state",
        ),
        Index("ix_llm_model_provider_model", "provider_id", "model_id"),
    )


class LLMPricingSnapshot(Base):
    """模型定价快照（不可变，多币种，按生效时间匹配）。"""

    __tablename__ = "llm_pricing_snapshot"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    model_id: Mapped[UUID] = mapped_column(
        ForeignKey("llm_model.id", ondelete="CASCADE"), nullable=False, index=True
    )
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    input_price_per_1k: Mapped[float | None] = mapped_column(Float, nullable=True)
    output_price_per_1k: Mapped[float | None] = mapped_column(Float, nullable=True)
    cached_input_price_per_1k: Mapped[float | None] = mapped_column(Float, nullable=True)
    reasoning_price_per_1k: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_free: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), default=False, nullable=False
    )
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    model: Mapped[LLMModel] = relationship()

    __table_args__ = (
        Index("ix_llm_pricing_model_effective", "model_id", "effective_from"),
    )


class AgentProfile(Base):
    """Profile — 主备模型、默认参数覆盖、预算、超时与重试策略。"""

    __tablename__ = "agent_profile"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    primary_model_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("llm_model.id", ondelete="RESTRICT"), nullable=True
    )
    fallback_model_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("llm_model.id", ondelete="RESTRICT"), nullable=True
    )
    params: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    budget: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    timeout_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retry_policy: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    version: Mapped[int] = mapped_column(Integer, server_default="1", default=1, nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean, server_default=text("true"), default=True, nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )


class Agent(Base):
    """Agent 配置 — 指令、Profile、上下文、工具白名单、运行参数与输出约束。"""

    __tablename__ = "agent"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    system_prompt: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    profile_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("agent_profile.id", ondelete="RESTRICT"), nullable=True
    )
    context_config: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    tools: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    tools_mode: Mapped[str] = mapped_column(
        String(16), server_default="intersect", default="intersect", nullable=False
    )
    run_params: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    output_constraints: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    allowed_override_fields: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    version: Mapped[int] = mapped_column(Integer, server_default="1", default=1, nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean, server_default=text("true"), default=True, nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    profile: Mapped[AgentProfile | None] = relationship()


class ConfigVersion(Base):
    """Agent/Profile 完整配置版本快照（append-only，回滚生成新版本）。"""

    __tablename__ = "config_version"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[UUID] = mapped_column(nullable=False)
    target_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    full_snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    diff_json: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    change_summary: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "target_type", "target_id", "version", name="uq_config_version_target_version"
        ),
        Index("ix_config_version_target", "target_type", "target_id"),
        CheckConstraint("target_type IN ('agent', 'agent_profile')", name="ck_config_version_type"),
    )


class ExecutionSnapshot(Base):
    """执行快照（run / call，append-only）。"""

    __tablename__ = "execution_snapshot"

    snapshot_id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    snapshot_type: Mapped[str] = mapped_column(String(16), nullable=False)
    run_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    call_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    agent_id: Mapped[UUID | None] = mapped_column(nullable=True)
    agent_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    agent_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    profile_id: Mapped[UUID | None] = mapped_column(nullable=True)
    profile_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider_id: Mapped[UUID | None] = mapped_column(nullable=True)
    model_id: Mapped[UUID | None] = mapped_column(nullable=True)
    model_config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    effective_params: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    degraded_params: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    config_resolution_trace: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        CheckConstraint("snapshot_type IN ('run', 'call')", name="ck_execution_snapshot_type"),
    )


class AnalysisRunRecord(Base):
    """任务级 run 记录（会话 1:N，系统测试 run 允许无项目/会话）。"""

    __tablename__ = "analysis_run_record"

    run_id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    session_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    task_type: Mapped[str] = mapped_column(String(32), nullable=False)
    project_id: Mapped[UUID | None] = mapped_column(nullable=True)
    requirement_id: Mapped[UUID | None] = mapped_column(nullable=True)
    triggered_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    agent_id: Mapped[UUID | None] = mapped_column(nullable=True)
    agent_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    agent_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    profile_id: Mapped[UUID | None] = mapped_column(nullable=True)
    profile_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    run_snapshot_id: Mapped[UUID | None] = mapped_column(nullable=True)
    primary_model_id: Mapped[UUID | None] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), server_default="running", default="running", nullable=False
    )
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    call_count: Mapped[int] = mapped_column(Integer, server_default="0", default=0, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, server_default="0", default=0, nullable=False)
    fallback_count: Mapped[int] = mapped_column(Integer, server_default="0", default=0, nullable=False)
    usage: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    cost_total: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    report_ref: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "task_type IN ('requirement_analysis', 'primary_analysis', 'report_generation', "
            "'conversation_intent', 'conversation_reply', 'report_review', 'review_quality', "
            "'wiki_organize', 'knowledge_candidate_detection', 'auxiliary_retrieval', "
            "'auxiliary_summary', 'auxiliary_wiki', 'capability_test', 'connection_test')",
            name="ck_analysis_run_task_type",
        ),
        Index("ix_analysis_run_project_created", "project_id", "created_at"),
    )


class LLMCallRecord(Base):
    """LLM 调用记录（每次尝试一条，append-only）。"""

    __tablename__ = "llm_call_record"

    call_id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("analysis_run_record.run_id", ondelete="RESTRICT"), nullable=False, index=True
    )
    task_type: Mapped[str] = mapped_column(String(32), nullable=False)
    session_id: Mapped[UUID | None] = mapped_column(nullable=True)
    step_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempt_index: Mapped[int] = mapped_column(Integer, server_default="0", default=0, nullable=False)
    retry_of_call_id: Mapped[UUID | None] = mapped_column(nullable=True)
    fallback_of_call_id: Mapped[UUID | None] = mapped_column(nullable=True)
    call_snapshot_id: Mapped[UUID | None] = mapped_column(nullable=True)
    agent_id: Mapped[UUID | None] = mapped_column(nullable=True)
    agent_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    agent_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    profile_id: Mapped[UUID | None] = mapped_column(nullable=True)
    profile_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider_id: Mapped[UUID | None] = mapped_column(nullable=True)
    model_id: Mapped[UUID | None] = mapped_column(nullable=True)
    requested_model_id: Mapped[str] = mapped_column(String(200), nullable=False)
    actual_model_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    adapter_protocol: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), server_default="success", nullable=False)
    error_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider_request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    usage: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    cache: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    io_meta: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ttft_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ttft_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    degraded_params: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    fallback_used: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), default=False, nullable=False
    )
    fallback_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    pricing_snapshot_id: Mapped[UUID | None] = mapped_column(nullable=True)
    cost_source: Mapped[str] = mapped_column(
        String(32), server_default="estimated", default="estimated", nullable=False
    )
    currency: Mapped[str | None] = mapped_column(String(8), nullable=True)
    input_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    output_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    cached_input_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    reasoning_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        Index("ix_llm_call_record_created_at", "created_at"),
        Index("ix_llm_call_record_provider_model", "provider_id", "actual_model_id"),
    )


class MCPAccessKey(Base):
    """MCP 访问密钥表。"""

    __tablename__ = "mcp_access_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 业务主键 — 16 字符 hex 串，用于 generate/revoke/verify 的外部引用
    key_id: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    project_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    role: Mapped[str] = mapped_column(String(16), server_default="dev", nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(12), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), server_default="", nullable=False)
    scopes: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    user: Mapped[User | None] = relationship()


class RequirementRelease(Base):
    """需求发布版本表。"""

    __tablename__ = "requirement_releases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), nullable=False)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("analysis_tasks.id"), nullable=True)
    release_code: Mapped[str] = mapped_column(String(100), nullable=False)
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)
    title: Mapped[str] = mapped_column(String(255), server_default="", nullable=False)
    content: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    context_json: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), server_default=ReleaseStatus.DRAFT, nullable=False
    )
    superseded_by: Mapped[int | None] = mapped_column(
        ForeignKey("requirement_releases.id"), nullable=True
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    project: Mapped[Project] = relationship()
    user: Mapped[User] = relationship()
    task: Mapped[AnalysisTask | None] = relationship()
    superseder: Mapped[RequirementRelease | None] = relationship(
        remote_side=[id], foreign_keys=[superseded_by]
    )

    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "release_code",
            "version",
            name="uq_requirement_release_code_version",
        ),
    )


class MCPToolCall(Base):
    """MCP 工具调用审计表。"""

    __tablename__ = "mcp_tool_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    access_key_id: Mapped[int | None] = mapped_column(
        ForeignKey("mcp_access_keys.id"), nullable=True
    )
    project_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    tool_name: Mapped[str] = mapped_column(String(200), nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    trace_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    arguments_json: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    result_summary: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), server_default="success", nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    response_chars: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    returned_count: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    degraded_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    access_key: Mapped[MCPAccessKey | None] = relationship()

    __table_args__ = (
        Index("ix_mcp_tool_calls_created_at", "created_at"),
        Index("ix_mcp_tool_calls_tool_created", "tool_name", "created_at"),
        Index("ix_mcp_tool_calls_outcome_created", "outcome", "created_at"),
    )


# ---------------------------------------------------------------------------
# V2 新增核心表（Batch 3 — L2 认知层）
# ---------------------------------------------------------------------------


class CognitiveSession(Base):
    """认知会话表 — V2 Runtime 核心实体。"""

    __tablename__ = "cognitive_sessions"

    session_id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(20), server_default=SessionStatus.CREATED.value, nullable=False
    )
    config: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    state: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_checkpoint_version: Mapped[int] = mapped_column(
        Integer, server_default="0", nullable=False
    )
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_session_id: Mapped[UUID | None] = mapped_column(nullable=True)
    source_artifact_revision_id: Mapped[UUID | None] = mapped_column(nullable=True)
    initial_cognition_version: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), server_default="v1", nullable=False)
    reviewable_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalization_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    total_reasoning_steps: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    total_tool_calls: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    status_history: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    project: Mapped[Project] = relationship()
    user: Mapped[User] = relationship()
    events: Mapped[list[Event]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    checkpoints: Mapped[list[Checkpoint]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    evidence_records: Mapped[list[EvidenceRecord]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    dimension_results: Mapped[list[DimensionResult]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )


class Event(Base):
    """事件流表 — 结构化推理链记录。"""

    __tablename__ = "events"

    event_id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    event_level: Mapped[str] = mapped_column(String(15), nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    producer: Mapped[str] = mapped_column(String(50), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    session: Mapped[CognitiveSession] = relationship(back_populates="events")

    __table_args__ = (
        UniqueConstraint("session_id", "sequence", name="uq_events_session_sequence"),
    )


class Checkpoint(Base):
    """检查点表 — 会话状态快照。"""

    __tablename__ = "checkpoints"

    checkpoint_id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    created_by: Mapped[str] = mapped_column(
        String(64), server_default="cognitive-rt", nullable=False
    )
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    state_summary: Mapped[dict] = mapped_column(JSON, nullable=False)
    diff: Mapped[dict] = mapped_column(
        JSON, server_default='{"added":[],"removed":[],"modified":[]}', nullable=False
    )
    hot_state: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    wiki_revision: Mapped[int] = mapped_column(
        Integer, server_default="0", nullable=False, comment="Checkpoint 对应 Runtime Wiki revision"
    )
    full_state_uri: Mapped[str | None] = mapped_column(String(512), nullable=True)
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, server_default="{}", nullable=False)

    session: Mapped[CognitiveSession] = relationship(back_populates="checkpoints")

    __table_args__ = (
        UniqueConstraint("session_id", "version", name="uq_checkpoint_session_version"),
        CheckConstraint("version >= 1", name="ck_version_positive"),
    )


class EvidenceRecord(Base):
    """证据记录表 — 分析结论的可追溯载体。"""

    __tablename__ = "evidence_records"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), server_default=EvidenceStatus.DISCOVERED.value, nullable=False
    )
    confidence_score: Mapped[float] = mapped_column(Float, server_default="0.5", nullable=False)
    confidence_level: Mapped[str] = mapped_column(
        String(16), server_default="medium", nullable=False
    )
    confidence_basis: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    source_context_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    source_uri: Mapped[str] = mapped_column(Text, nullable=False)
    source_display_name: Mapped[str] = mapped_column(String(256), server_default="", nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    dimension_refs: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    step_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tool_call_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    verified_by: Mapped[str] = mapped_column(String(64), server_default="", nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    session: Mapped[CognitiveSession] = relationship(back_populates="evidence_records")

    __table_args__ = (
        CheckConstraint(
            "confidence_score >= 0.0 AND confidence_score <= 1.0",
            name="ck_evidence_confidence_score",
        ),
    )


class EvidenceRelation(Base):
    """证据关系表 — 证据间的关系链。"""

    __tablename__ = "evidence_relations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False
    )
    source_evidence_id: Mapped[str] = mapped_column(
        ForeignKey("evidence_records.id", ondelete="CASCADE"), nullable=False
    )
    target_evidence_id: Mapped[str] = mapped_column(
        ForeignKey("evidence_records.id", ondelete="CASCADE"), nullable=False
    )
    relation_type: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, server_default="1.0", nullable=False)
    rationale: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="ck_evidence_relation_confidence",
        ),
        CheckConstraint("source_evidence_id != target_evidence_id", name="no_self_relation"),
    )


class DimensionResult(Base):
    """七维度评估结果表。"""

    __tablename__ = "dimension_results"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"), nullable=False
    )
    dimension_id: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), server_default=DimensionStatus.PENDING.value, nullable=False
    )
    risk_level: Mapped[str] = mapped_column(String(20), server_default="none", nullable=False)
    evidence_count: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    summary: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    detail: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    session: Mapped[CognitiveSession] = relationship(back_populates="dimension_results")

    __table_args__ = (
        UniqueConstraint("session_id", "dimension_id", name="uq_dimension_session_id"),
    )


# ---------------------------------------------------------------------------
# V2 L0/L1 索引表（Batch 2 — 原始数据与结构化事实）
# ---------------------------------------------------------------------------


class RawContext(Base):
    """L0 原始上下文元数据指针表 — 记录原始文件/仓库的元信息。"""

    __tablename__ = "raw_context"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(String(30), nullable=False)
    uri: Mapped[str] = mapped_column(String(500), nullable=False)
    original_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    size_bytes: Mapped[int] = mapped_column(nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(20), server_default="upload", nullable=False)
    superseded_by: Mapped[UUID | None] = mapped_column(ForeignKey("raw_context.id"), nullable=True)
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    metadata_: Mapped[dict] = mapped_column("metadata_", JSON, server_default="{}", nullable=False)

    project: Mapped[Project] = relationship(back_populates="raw_contexts")

    __table_args__ = (
        CheckConstraint(
            "type IN ('document', 'repo_snapshot', 'git_history', 'other')",
            name="ck_raw_context_type",
        ),
        CheckConstraint(
            "source IN ('upload', 'cli', 'mcp')",
            name="ck_raw_context_source",
        ),
    )


class Chunk(Base):
    """L1 文档 Chunk 表 — 文档切分后的结构化文本片段。"""

    __tablename__ = "chunks"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    raw_context_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("raw_context.id", ondelete="SET NULL"), nullable=True
    )
    chunk_type: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    text_uri: Mapped[str | None] = mapped_column(String(500), nullable=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    offset_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    offset_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    section_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    embedding: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    embedding_signature: Mapped[str | None] = mapped_column(String(256), nullable=True)
    is_stale: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    project: Mapped[Project] = relationship(back_populates="chunks")
    raw_context: Mapped[RawContext | None] = relationship(backref="chunks_rel")

    __table_args__ = (
        CheckConstraint(
            "chunk_type IN ('paragraph', 'section', 'heading', 'table', 'list')",
            name="ck_chunks_type",
        ),
    )


class CodeModule(Base):
    """L1 代码模块表 — 模块/类/函数的结构化提取结果。"""

    __tablename__ = "code_modules"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    source_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("project_sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    module_type: Mapped[str] = mapped_column(String(20), nullable=False)
    qualified_name: Mapped[str] = mapped_column(String(500), nullable=False)
    short_name: Mapped[str] = mapped_column(String(100), nullable=False)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    line_start: Mapped[int] = mapped_column(Integer, nullable=False)
    line_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    signature: Mapped[str | None] = mapped_column(Text, nullable=True)
    docstring: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    embedding_signature: Mapped[str | None] = mapped_column(String(256), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_stale: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    project: Mapped[Project] = relationship(back_populates="code_modules_list")

    __table_args__ = (
        CheckConstraint(
            "module_type IN ('module', 'class', 'function', 'method')",
            name="ck_code_modules_type",
        ),
    )


class CodeDependency(Base):
    """L1 代码依赖关系表 — 模块间依赖关系。"""

    __tablename__ = "code_dependencies"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    source_module_id: Mapped[UUID] = mapped_column(
        ForeignKey("code_modules.id", ondelete="CASCADE"), nullable=False
    )
    target_module_id: Mapped[UUID] = mapped_column(
        ForeignKey("code_modules.id", ondelete="CASCADE"), nullable=False
    )
    dep_type: Mapped[str] = mapped_column(String(20), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, server_default="0.7", nullable=False)
    evidence: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    rule_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_stale: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    project: Mapped[Project] = relationship()

    __table_args__ = (
        CheckConstraint(
            "dep_type IN ('import', 'call', 'inherit', 'compose')",
            name="ck_code_deps_type",
        ),
        CheckConstraint(
            "source_module_id != target_module_id",
            name="ck_code_deps_no_self",
        ),
        UniqueConstraint(
            "project_id",
            "source_module_id",
            "target_module_id",
            "dep_type",
            name="uq_code_deps_edge",
        ),
    )


class GitCommit(Base):
    """L1 Git 提交事实表 — 仓库提交历史的结构化记录。"""

    __tablename__ = "git_commits"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    source_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("project_sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    commit_hash: Mapped[str] = mapped_column(String(40), nullable=False)
    author: Mapped[str] = mapped_column(String(200), nullable=False)
    author_email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    committed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    changed_files: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    diff_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_stale: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    project: Mapped[Project] = relationship(back_populates="git_commits")

    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "source_id",
            "commit_hash",
            name="uq_git_commits_project_source_hash",
        ),
        Index("idx_git_commits_project_committed", "project_id", "committed_at"),
        Index("idx_git_commits_project_author", "project_id", "author"),
    )


class RequirementCodeLink(Base):
    """L1 需求-代码关联表 — 需求文档与代码模块之间的关联证据。"""

    __tablename__ = "requirement_code_links"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    chunk_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("chunks.id", ondelete="CASCADE"), nullable=True
    )
    requirement_node_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    requirement_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    code_module_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("code_modules.id", ondelete="CASCADE"), nullable=True
    )
    link_type: Mapped[str] = mapped_column(String(20), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, server_default="0.5", nullable=False)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_json: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    rule_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_stale: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    project: Mapped[Project] = relationship()

    __table_args__ = (
        CheckConstraint(
            "link_type IN ('filename_match', 'annotation', 'llm_inferred', 'rule_match')",
            name="ck_req_code_links_type",
        ),
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="ck_req_code_links_confidence",
        ),
        Index(
            "idx_req_code_links_requirement_node",
            "project_id",
            "requirement_node_id",
        ),
        Index(
            "idx_req_code_links_requirement_key",
            "project_id",
            "requirement_key",
        ),
    )


class OutputTask(Base):
    """输出任务表 — 报告生成任务持久化。"""

    __tablename__ = "output_tasks"

    task_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), server_default="pending", nullable=False)
    output_format: Mapped[str] = mapped_column(
        String(20), server_default="markdown", nullable=False
    )
    template_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    output_uri: Mapped[str | None] = mapped_column(String(500), nullable=True)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    error: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KnowledgeOutbox(Base):
    """知识沉淀 Outbox — ReqRadar 运行时业务表（只负责可靠投递，不维护知识状态）。

    P0-B 骨架：P2 由 knowledge_precipitator 写入、ReqRadar worker 使用 operation_id
    重试投递到 knowledge-service；超过 max_retries 进入 dead_letter，支持人工重投/过期清理。
    """

    __tablename__ = "knowledge_outbox"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    session_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    operation_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, server_default="{}")
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, server_default="5")
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','processing','delivered','dead_letter')",
            name="ck_knowledge_outbox_status",
        ),
        Index("ix_knowledge_outbox_status_retry", "status", "next_retry_at"),
    )


# ---------------------------------------------------------------------------
# Runtime Wiki（ReqRadar 运行时工作记忆，与长期知识分表分生命周期）
# ---------------------------------------------------------------------------


class RuntimeWiki(Base):
    """Session 级运行时工作记忆文档快照 + revision。"""

    __tablename__ = "runtime_wikis"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    revision: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    content: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    entries: Mapped[list[RuntimeWikiEntry]] = relationship(
        back_populates="wiki", cascade="all, delete-orphan"
    )


class RuntimeWikiEntry(Base):
    """Runtime Wiki 条目级来源/置信度/更新时间。"""

    __tablename__ = "runtime_wiki_entries"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    wiki_id: Mapped[UUID] = mapped_column(
        ForeignKey("runtime_wikis.id", ondelete="CASCADE"), nullable=False, index=True
    )
    section: Mapped[str] = mapped_column(String(128), nullable=False)
    key: Mapped[str] = mapped_column(String(256), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    source_refs: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    confidence: Mapped[float] = mapped_column(Float, server_default="0.5", nullable=False)
    status: Mapped[str] = mapped_column(String(20), server_default="active", nullable=False)
    memory_type: Mapped[str] = mapped_column(String(16), server_default="FACT", nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    supersedes: Mapped[str | None] = mapped_column(String(64), nullable=True)
    conflicts_with: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), server_default="v1", nullable=False)
    source_session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    wiki: Mapped[RuntimeWiki] = relationship(back_populates="entries")

    __table_args__ = (
        UniqueConstraint("wiki_id", "section", "key", name="uq_runtime_wiki_entry_key"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_runtime_wiki_confidence"),
    )


class RuntimeWikiRevision(Base):
    """Runtime Wiki revision 快照（Checkpoint 恢复对齐用）。"""

    __tablename__ = "runtime_wiki_revisions"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    wiki_id: Mapped[UUID] = mapped_column(
        ForeignKey("runtime_wikis.id", ondelete="CASCADE"), nullable=False, index=True
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (UniqueConstraint("wiki_id", "revision", name="uq_runtime_wiki_revision"),)


# ---------------------------------------------------------------------------
# 认知构建任务与项目操作审计（跨服务构建编排 / 可追溯操作记录）
# ---------------------------------------------------------------------------


class CognitionBuildTask(Base):
    """项目级认知构建任务 — 代码索引/依赖/Git/关联/治理的异步编排。"""

    __tablename__ = "cognition_build_task"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    task_type: Mapped[str] = mapped_column(String(32), server_default="cognition_build")
    trigger: Mapped[str] = mapped_column(String(32), server_default="manual")
    status: Mapped[str] = mapped_column(String(20), server_default="pending", nullable=False)
    current_step: Mapped[str | None] = mapped_column(String(50), nullable=True)
    options: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    stats: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    warnings: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    actor: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    steps: Mapped[list[CognitionBuildStep]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="CognitionBuildStep.step_order"
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'cancelled')",
            name="ck_cognition_build_task_status",
        ),
        UniqueConstraint(
            "project_id", "idempotency_key", name="uq_cognition_build_task_idempotency"
        ),
        Index("ix_cognition_build_task_project_created", "project_id", "created_at"),
        Index("ix_cognition_build_task_status", "status"),
    )


class CognitionBuildStep(Base):
    """认知构建任务步骤 — 每步独立状态、统计与错误。"""

    __tablename__ = "cognition_build_step"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    task_id: Mapped[UUID] = mapped_column(
        ForeignKey("cognition_build_task.id", ondelete="CASCADE"), nullable=False, index=True
    )
    step_key: Mapped[str] = mapped_column(String(50), nullable=False)
    step_order: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    status: Mapped[str] = mapped_column(String(20), server_default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    total: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    processed: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    stats: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    warnings: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    task: Mapped[CognitionBuildTask] = relationship(back_populates="steps")

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'skipped', 'cancelled')",
            name="ck_cognition_build_step_status",
        ),
        UniqueConstraint("task_id", "step_key", name="uq_cognition_build_step_key"),
    )


class ProjectCognitionVersion(Base):
    """项目认知版本（ingestion-service 独占写入，BFF/cognitive-rt 只读）。"""

    __tablename__ = "project_cognition_version"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(nullable=False, index=True)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    source_nomination_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approval_batch_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    build_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("project_id", "version_no", name="uq_project_cognition_version"),
    )


class EvaluationTask(Base):
    """基准评测任务（独立于项目知识库，禁止进入检索/图谱/MCP）。"""

    __tablename__ = "evaluation_task"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    task_key: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    difficulty: Mapped[str] = mapped_column(String(16), server_default="medium", nullable=False)
    split: Mapped[str] = mapped_column(String(16), server_default="dev", nullable=False)
    status: Mapped[str] = mapped_column(String(16), server_default="draft", nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    repo_scope: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    snapshot_ref: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    source_provenance: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    gold_items: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    negative_examples: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    rubric: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    exclusion_list: Mapped[list] = mapped_column(JSON, server_default="[]", nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("project_id", "task_key", name="uq_evaluation_task_key"),
        CheckConstraint(
            "split IN ('dev', 'holdout')", name="ck_evaluation_task_split"
        ),
        CheckConstraint(
            "status IN ('draft', 'reviewed', 'locked')", name="ck_evaluation_task_status"
        ),
        Index("ix_evaluation_task_project_split", "project_id", "split"),
    )


class EvaluationRun(Base):
    """基准评测运行记录（A/B/C 组、答案、trace、评分）。"""

    __tablename__ = "evaluation_run"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    task_id: Mapped[UUID] = mapped_column(
        ForeignKey("evaluation_task.id", ondelete="CASCADE"), nullable=False, index=True
    )
    arm: Mapped[str] = mapped_column(String(8), nullable=False)
    repeat_index: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)
    status: Mapped[str] = mapped_column(String(16), server_default="succeeded", nullable=False)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    harness_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    config: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    output: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    trace: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    tokens: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    score: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        CheckConstraint("arm IN ('A', 'B', 'C')", name="ck_evaluation_run_arm"),
        Index("ix_evaluation_run_project_arm", "project_id", "arm"),
    )


class OperationAuditLog(Base):
    """项目操作审计（append-only）— 覆盖数据源/构建/导入/评测等非知识域操作。"""

    __tablename__ = "operation_audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    task_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    detail: Mapped[dict] = mapped_column(JSON, server_default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        Index("ix_operation_audit_project_created", "project_id", "created_at"),
        Index("ix_operation_audit_action_created", "action", "created_at"),
    )
