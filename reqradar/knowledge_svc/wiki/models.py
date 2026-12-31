"""Project Wiki / Knowledge Nomination / Consumption ORM 模型（knowledge schema）。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from reqradar.knowledge_svc.db.base import Base


def _now() -> datetime:
    return datetime.now(UTC)


class ProjectWikiEntry(Base):
    __tablename__ = "project_wiki_entry"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(nullable=False, index=True)
    section: Mapped[str] = mapped_column(String(128), nullable=False)
    key: Mapped[str] = mapped_column(String(256), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    memory_type: Mapped[str] = mapped_column(String(16), default="FACT", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    source_refs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    supersedes: Mapped[str | None] = mapped_column(String(64), nullable=True)
    conflicts_with: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), default="v1", nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)

    __table_args__ = (
        UniqueConstraint("project_id", "content_fingerprint", name="uq_project_wiki_fingerprint"),
        CheckConstraint(
            "memory_type IN ('FACT','DECISION','FINDING','ASSUMPTION','EXPERIENCE')",
            name="ck_project_wiki_memory_type",
        ),
        CheckConstraint(
            "status IN ('ACTIVE','SUPERSEDED','CONFLICTED','ARCHIVED')",
            name="ck_project_wiki_status",
        ),
        Index("ix_project_wiki_project_status", "project_id", "status"),
    )


class ProjectWikiRevision(Base):
    __tablename__ = "project_wiki_revision"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    entry_id: Mapped[uuid.UUID] = mapped_column(nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)

    __table_args__ = (
        UniqueConstraint("entry_id", "revision", name="uq_project_wiki_revision"),
    )


class KnowledgeNomination(Base):
    __tablename__ = "knowledge_nomination"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(nullable=False, index=True)
    content_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    knowledge_type: Mapped[str] = mapped_column(String(32), default="constraint", nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    approval_batch_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    submitted_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    processing_status: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)

    __table_args__ = (
        UniqueConstraint("project_id", "content_fingerprint", name="uq_nomination_project_fingerprint"),
        Index("ix_nomination_project_status", "project_id", "status"),
    )


class KnowledgeNominationSource(Base):
    __tablename__ = "knowledge_nomination_source"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    nomination_id: Mapped[uuid.UUID] = mapped_column(nullable=False, index=True)
    source_type: Mapped[str] = mapped_column(String(24), nullable=False)
    session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_refs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "source_type IN ('AGENT','USER','FINALIZATION')", name="ck_nomination_source_type"
        ),
    )


class KnowledgeNominationDuplicate(Base):
    __tablename__ = "knowledge_nomination_duplicate"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    nomination_id: Mapped[uuid.UUID] = mapped_column(nullable=False, index=True)
    duplicate_nomination_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    reason: Mapped[str] = mapped_column(String(255), default="same_fingerprint", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class KnowledgeConsumption(Base):
    __tablename__ = "knowledge_consumption"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    knowledge_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(nullable=False, index=True)
    session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    consumer_type: Mapped[str] = mapped_column(String(32), default="tool_return", nullable=False)
    referenced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    reference_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "knowledge_id", "project_id", "session_id", "run_id", "consumer_type",
            name="uq_knowledge_consumption_ref",
        ),
    )


__all__ = [
    "KnowledgeConsumption",
    "KnowledgeNomination",
    "KnowledgeNominationDuplicate",
    "KnowledgeNominationSource",
    "ProjectWikiEntry",
    "ProjectWikiRevision",
]
