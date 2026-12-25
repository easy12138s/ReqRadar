"""SQLAlchemy ORM 模型：knowledge_node / node_embedding / embedding_state。

ReqRadar 适配（相对 MemLake c22b50d）：
- 表统一落在 `knowledge` schema（由 Base.metadata 指定）；
- 移除 System / SystemProject / RequirementCounter；以 `project_id` 为唯一项目范围；
- Requirement 投影以 `project_id + external_id` 为幂等锚点，`requirement_key` 可选且按 project 唯一；
- 时间字段统一 timestamptz；
- 增加治理列 `freshness` / `confidence_score` / `quality`（与审批状态分离）。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    DateTime,
    Float,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from reqradar.knowledge_svc.db.base import Base

DEFAULT_EMBEDDING_DIMENSION = 1024


class KnowledgeNode(Base):
    """知识节点，统一存储各类实体（ProjectProfile/Requirement/ModuleProfile 等）。"""

    __tablename__ = "knowledge_node"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
        comment="所属项目（ReqRadar projects.id）",
    )
    requirement_key: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="需求业务键（Requirement 投影可选，按 project 唯一）",
    )
    type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        comment="节点类型（注册表 canonical 名）",
    )
    title: Mapped[str] = mapped_column(Text, nullable=False, comment="节点标题")
    content: Mapped[str] = mapped_column(Text, nullable=False, comment="节点正文内容")
    content_tsv: Mapped[Any] = mapped_column(
        TSVECTOR(), nullable=True, comment="全文检索向量（触发器自动维护）"
    )
    properties: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        comment="类型特有属性（schema 规范见注册表）",
    )
    tags: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        server_default=text("'[]'::jsonb"),
        comment="标签数组",
    )
    source: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        comment="统一 provenance 结构（origin/session/evidence/release 等）",
    )
    quality: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        comment="质量元数据（verification_count/human_verified/last_verified_at 等）",
    )
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="approved",
        server_default=text("'approved'"),
        comment="节点生命周期状态: approved/archived",
    )
    freshness: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="active",
        server_default=text("'active'"),
        comment="知识时效: active/stale/conflicted/deprecated/superseded",
    )
    provenance_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="ai_inferred",
        server_default=text("'ai_inferred'"),
        comment="来源类型: code_fact/document_fact/human_confirmed/ai_inferred",
    )
    trust_level: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="candidate",
        server_default=text("'candidate'"),
        comment="可信等级: verified/sourced/candidate/needs_review",
    )
    impact_level: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="normal",
        server_default=text("'normal'"),
        comment="影响级别: normal/important/critical",
    )
    confidence_score: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=1.0,
        server_default=text("1.0"),
        comment="置信度 0~1",
    )
    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
        comment="版本号，从 1 开始递增",
    )
    created_by: Mapped[str] = mapped_column(
        Text, nullable=False, comment="创建者（user_id / MCP key ID / system:*）"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="创建时间（UTC）",
    )
    is_deleted: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        server_default=text("false"),
        comment="软删除标记",
    )

    __table_args__ = (
        Index("idx_node_project_type_status", "project_id", "type", "status"),
        Index("idx_node_project_freshness", "project_id", "freshness"),
        Index("idx_node_project_trust", "project_id", "trust_level"),
        Index("idx_node_project_tags", "tags", postgresql_using="gin"),
        Index("idx_node_tsv", "content_tsv", postgresql_using="gin"),
        Index("idx_node_requirement_key", "requirement_key"),
        Index(
            "idx_node_source_gin",
            "source",
            postgresql_using="gin",
            postgresql_ops={"source": "jsonb_path_ops"},
        ),
        Index(
            "idx_node_code_name",
            text("(properties->>'name')"),
            postgresql_where=text("type = 'CodeSnippet'"),
        ),
        Index(
            "idx_node_code_path",
            text("(properties->>'file_path')"),
            postgresql_where=text("type = 'CodeSnippet'"),
        ),
        UniqueConstraint(
            "project_id",
            "requirement_key",
            name="uq_node_project_requirement_key",
        ),
    )


class KnowledgeNodeRevision(Base):
    """知识节点版本历史（append-only，每次 version 递增写入一条同版本快照）。"""

    __tablename__ = "knowledge_node_revision"

    seq: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        nullable=False,
        comment="全局单调水位（P3 水位使用）",
    )
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    node_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    properties: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    tags: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    source: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    quality: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    freshness: Mapped[str] = mapped_column(String(16), nullable=False)
    provenance_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="ai_inferred", server_default=text("'ai_inferred'")
    )
    trust_level: Mapped[str] = mapped_column(
        String(32), nullable=False, default="candidate", server_default=text("'candidate'")
    )
    impact_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default="normal", server_default=text("'normal'")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False)
    requirement_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    operation_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("node_id", "version", name="uq_node_revision_node_version"),
        UniqueConstraint("seq", name="uq_node_revision_seq"),
        Index("idx_node_revision_project_seq", "project_id", "seq"),
        Index("idx_node_revision_node", "node_id", "version"),
    )


class CognitionWatermark(Base):
    """认知水位（P3 gate：用于认知差异对比与历史时间线）。"""

    __tablename__ = "cognition_watermark"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    revision_seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_revisions: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    indexed_revision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("idx_cognition_watermark_project_created", "project_id", "created_at"),
    )


class NodeEmbedding(Base):
    """节点多向量 facet 表（按字段独立 embed，检索 max-pooling）。"""

    __tablename__ = "node_embedding"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        comment="所属知识节点",
    )
    facet: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="facet 名: content / 属性键（root_cause 等）",
    )
    profile_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        server_default=text("'knowledge_default'"),
        comment="生成该向量的 embedding profile",
    )
    model_signature: Mapped[str | None] = mapped_column(
        String(256),
        nullable=True,
        comment="生成该向量的 embedding 模型/Profile 签名（旧向量按签名隔离）",
    )
    content_vector: Mapped[list[float] | None] = mapped_column(
        Vector(DEFAULT_EMBEDDING_DIMENSION),
        nullable=True,
        comment="facet 向量（knowledge_default profile，1024 维）",
    )

    __table_args__ = (
        Index("idx_node_embedding_node", "node_id"),
        Index("idx_node_embedding_node_facet", "node_id", "facet", unique=True),
        Index("idx_node_embedding_profile_signature", "profile_id", "model_signature"),
        Index(
            "idx_node_embedding_vector",
            "content_vector",
            postgresql_using="hnsw",
            postgresql_with={"m": 32, "ef_construction": 400},
            postgresql_ops={"content_vector": "vector_ip_ops"},
        ),
    )


class EmbeddingState(Base):
    """embedding 模型/provider 变更记录（每检测到一次切换插入一行，留历史审计）。"""

    __tablename__ = "embedding_state"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    signature: Mapped[str] = mapped_column(
        String(256), nullable=False, comment="embedding 签名，格式 profile:provider:model:dimension"
    )
    profile_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="embedding profile（knowledge_default 等）"
    )
    model: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="模型名")
    dimension: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="向量维度")
    version: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="profile 版本")
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="检测到该签名的时间（UTC）",
    )

    __table_args__ = (Index("idx_embedding_state_detected_at", "detected_at"),)
