"""analysis v1.3 knowledge schema: project wiki, knowledge nomination, consumption

Revision ID: m2a3b4c5d6e7
Revises: l0a1b2c3d4e6
Create Date: 2026-12-31
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op  # type: ignore[attr-defined]

revision: str = "m2a3b4c5d6e7"
down_revision: Union[str, None] = "l0a1b2c3d4e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _ts(name: str):
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "project_wiki_entry",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("section", sa.String(length=128), nullable=False),
        sa.Column("key", sa.String(length=256), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("memory_type", sa.String(length=16), nullable=False, server_default="FACT"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ACTIVE"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("source_refs", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("supersedes", sa.String(length=64), nullable=True),
        sa.Column("conflicts_with", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("schema_version", sa.String(length=16), nullable=False, server_default="v1"),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("project_id", "content_fingerprint", name="uq_project_wiki_fingerprint"),
        sa.CheckConstraint(
            "memory_type IN ('FACT','DECISION','FINDING','ASSUMPTION','EXPERIENCE')",
            name="ck_project_wiki_memory_type",
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE','SUPERSEDED','CONFLICTED','ARCHIVED')", name="ck_project_wiki_status"
        ),
        schema="knowledge",
    )
    op.create_index("ix_project_wiki_entry_project_id", "project_wiki_entry", ["project_id"], schema="knowledge")
    op.create_index(
        "ix_project_wiki_project_status", "project_wiki_entry", ["project_id", "status"], schema="knowledge"
    )
    op.create_table(
        "project_wiki_revision",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False, server_default="{}"),
        _ts("created_at"),
        sa.UniqueConstraint("entry_id", "revision", name="uq_project_wiki_revision"),
        schema="knowledge",
    )
    op.create_index("ix_project_wiki_revision_entry_id", "project_wiki_revision", ["entry_id"], schema="knowledge")
    op.create_table(
        "knowledge_nomination",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("content_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("knowledge_type", sa.String(length=32), nullable=False, server_default="constraint"),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("approval_batch_id", sa.String(length=128), nullable=True),
        sa.Column("submitted_by", sa.String(length=128), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processing_status", sa.JSON(), nullable=False, server_default="{}"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("project_id", "content_fingerprint", name="uq_nomination_project_fingerprint"),
        schema="knowledge",
    )
    op.create_index("ix_knowledge_nomination_project_id", "knowledge_nomination", ["project_id"], schema="knowledge")
    op.create_index(
        "ix_nomination_project_status", "knowledge_nomination", ["project_id", "status"], schema="knowledge"
    )
    op.create_table(
        "knowledge_nomination_source",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("nomination_id", sa.Uuid(), nullable=False),
        sa.Column("source_type", sa.String(length=24), nullable=False),
        sa.Column("session_id", sa.String(length=64), nullable=True),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("actor", sa.String(length=128), nullable=True),
        sa.Column("source_refs", sa.JSON(), nullable=False, server_default="[]"),
        _ts("created_at"),
        sa.CheckConstraint("source_type IN ('AGENT','USER','FINALIZATION')", name="ck_nomination_source_type"),
        schema="knowledge",
    )
    op.create_index(
        "ix_knowledge_nomination_source_nomination_id",
        "knowledge_nomination_source",
        ["nomination_id"],
        schema="knowledge",
    )
    op.create_table(
        "knowledge_nomination_duplicate",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("nomination_id", sa.Uuid(), nullable=False),
        sa.Column("duplicate_nomination_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.String(length=255), nullable=False, server_default="same_fingerprint"),
        _ts("created_at"),
        schema="knowledge",
    )
    op.create_index(
        "ix_knowledge_nomination_duplicate_nomination_id",
        "knowledge_nomination_duplicate",
        ["nomination_id"],
        schema="knowledge",
    )
    op.create_table(
        "knowledge_consumption",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("knowledge_id", sa.String(length=128), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.String(length=64), nullable=True),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("consumer_type", sa.String(length=32), nullable=False, server_default="tool_return"),
        _ts("referenced_at"),
        sa.Column("reference_count", sa.Integer(), nullable=False, server_default="1"),
        sa.UniqueConstraint(
            "knowledge_id", "project_id", "session_id", "run_id", "consumer_type",
            name="uq_knowledge_consumption_ref",
        ),
        schema="knowledge",
    )
    op.create_index(
        "ix_knowledge_consumption_knowledge_id", "knowledge_consumption", ["knowledge_id"], schema="knowledge"
    )
    op.create_index(
        "ix_knowledge_consumption_project_id", "knowledge_consumption", ["project_id"], schema="knowledge"
    )


def downgrade() -> None:
    for table in (
        "knowledge_consumption",
        "knowledge_nomination_duplicate",
        "knowledge_nomination_source",
        "knowledge_nomination",
        "project_wiki_revision",
        "project_wiki_entry",
    ):
        op.drop_table(table, schema="knowledge")
