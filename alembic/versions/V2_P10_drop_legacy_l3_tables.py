"""drop legacy l3_knowledge and entity_links tables (P2-b cleanup)

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-12-22
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op

revision: str = "f6a7b8c9d0e1"
down_revision: Union[str, None] = "e5f6a7b8c9d0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 旧 L3 / EntityLink 已由 knowledge-service knowledge schema + AGE 图谱替代；
    # 开发期无存量迁移，直接删除旧表（保留迁移历史）。
    op.execute("DROP TABLE IF EXISTS entity_links")
    op.execute("DROP TABLE IF EXISTS l3_knowledge")


def downgrade() -> None:
    op.create_table(
        "l3_knowledge",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("knowledge_type", sa.String(32), nullable=False),
        sa.Column("freshness", sa.String(20), server_default="active", nullable=False),
        sa.Column("confidence_score", sa.Float, server_default="0.5", nullable=False),
        sa.Column("confidence_data", sa.JSON, server_default=sa.text("'{}'"), nullable=False),
        sa.Column("source_session_ids", sa.JSON, server_default=sa.text("'[]'"), nullable=False),
        sa.Column("superseded_by", sa.String(36), nullable=True),
        sa.Column("payload", sa.JSON, server_default=sa.text("'{}'"), nullable=False),
        sa.Column("evidence_ref", sa.Text, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
    )
    op.create_index("ix_l3_knowledge_project_id", "l3_knowledge", ["project_id"])
    op.create_table(
        "entity_links",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_layer", sa.String(8), nullable=False),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("source_id", sa.String(36), nullable=False),
        sa.Column("target_layer", sa.String(8), nullable=False),
        sa.Column("target_type", sa.String(32), nullable=False),
        sa.Column("target_id", sa.String(36), nullable=False),
        sa.Column("relation_type", sa.String(16), nullable=False),
        sa.Column("confidence", sa.Float, server_default="0.5", nullable=False),
        sa.Column("source_session_id", sa.String(36), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("is_stale", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "project_id",
            "source_type",
            "source_id",
            "target_type",
            "target_id",
            "relation_type",
            name="uq_entity_link",
        ),
    )
    op.create_index("ix_entity_links_project_id", "entity_links", ["project_id"])
    op.create_index(
        "ix_entity_links_source", "entity_links", ["project_id", "source_type", "source_id"]
    )
    op.create_index(
        "ix_entity_links_target", "entity_links", ["project_id", "target_type", "target_id"]
    )
