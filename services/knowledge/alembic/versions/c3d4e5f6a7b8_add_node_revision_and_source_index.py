"""add knowledge_node_revision and source gin index

Revision ID: c3d4e5f6a7b8
Revises: b7d8e9f0a1b2
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op  # type: ignore[attr-defined]

revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, None] = "b7d8e9f0a1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "knowledge_node_revision",
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "tags",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "source",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "quality",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("freshness", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.Column("requirement_key", sa.String(length=64), nullable=True),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("operation_id", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("node_id", "version", name="uq_node_revision_node_version"),
        sa.UniqueConstraint("seq", name="uq_node_revision_seq"),
        schema="knowledge",
    )
    op.create_index(
        "idx_node_revision_project_seq",
        "knowledge_node_revision",
        ["project_id", "seq"],
        unique=False,
        schema="knowledge",
    )
    op.create_index(
        "idx_node_revision_node",
        "knowledge_node_revision",
        ["node_id", "version"],
        unique=False,
        schema="knowledge",
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_node_source_gin "
        "ON knowledge.knowledge_node USING gin (source jsonb_path_ops)"
    )
    # 基线回填：为每个既有节点写入当前版本快照；大表可按 project_id 分批执行，
    # ON CONFLICT DO NOTHING 保证迁移可重入。
    op.execute(
        """
        INSERT INTO knowledge.knowledge_node_revision (
            node_id, project_id, version, action, title, content,
            properties, tags, source, quality, freshness, status,
            confidence_score, requirement_key, actor, operation_id, created_at
        )
        SELECT
            id, project_id, version, 'backfill', title, content,
            properties, tags, source, quality, freshness, status,
            confidence_score, requirement_key,
            'system:revision-backfill', NULL, now()
        FROM knowledge.knowledge_node
        ON CONFLICT (node_id, version) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS knowledge.idx_node_source_gin")
    op.drop_index(
        "idx_node_revision_node", table_name="knowledge_node_revision", schema="knowledge"
    )
    op.drop_index(
        "idx_node_revision_project_seq",
        table_name="knowledge_node_revision",
        schema="knowledge",
    )
    op.drop_table("knowledge_node_revision", schema="knowledge")
