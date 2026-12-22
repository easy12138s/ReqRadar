"""add l3_knowledge, output_tasks tables and mcp_access_keys.key_id column

Revision ID: c3d4e5f6a7b8
Revises: f8e9d0c1b2a3
Create Date: 2026-07-24

补齐遗漏的迁移脚本：
- l3_knowledge 表（之前仅靠 Base.metadata.create_all 创建）
- output_tasks 表（同上）
- mcp_access_keys 表新增 key_id 列 + user_id 改 nullable
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op

revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, None] = "f8e9d0c1b2a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _is_postgres() -> bool:
    """检测当前数据库方言是否为 PostgreSQL。"""
    bind = op.get_bind()
    return bind.dialect.name == "postgresql"


def upgrade() -> None:
    # 1. 创建 l3_knowledge 表
    op.create_table(
        "l3_knowledge",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("knowledge_type", sa.String(32), nullable=False),
        sa.Column("freshness", sa.String(20), server_default="active", nullable=False),
        sa.Column("confidence_score", sa.Float, server_default="0.5", nullable=False),
        sa.Column("confidence_data", sa.JSON, server_default=sa.text("'{}'"), nullable=False),
        sa.Column("source_session_ids", sa.JSON, server_default=sa.text("'[]'"), nullable=False),
        sa.Column("superseded_by", sa.String(36), nullable=True),
        # 从内存字典迁移到 PG 持久化的业务内容字段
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

    # 2. 创建 output_tasks 表
    op.create_table(
        "output_tasks",
        sa.Column("task_id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), nullable=False, index=True),
        sa.Column("status", sa.String(20), server_default="pending", nullable=False),
        sa.Column("output_format", sa.String(20), server_default="markdown", nullable=False),
        sa.Column("template_id", sa.String(50), nullable=True),
        sa.Column("output_uri", sa.String(500), nullable=True),
        sa.Column("content", sa.Text, nullable=True),
        sa.Column("size_bytes", sa.Integer, server_default="0", nullable=False),
        sa.Column("error", sa.Text, server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )

    # 3. mcp_access_keys 表新增 key_id 列 + user_id 改 nullable
    # SQLite 需要 batch_alter_table
    with op.batch_alter_table("mcp_access_keys") as batch_op:
        batch_op.add_column(sa.Column("key_id", sa.String(32), nullable=True))
        batch_op.alter_column("user_id", existing_type=sa.Uuid(), nullable=True)

    # 回填 key_id：用 key_prefix + id 拼接作为临时值（已有数据很少）
    op.execute(
        "UPDATE mcp_access_keys SET key_id = key_prefix || CAST(id AS TEXT) WHERE key_id IS NULL"
    )

    # 设置 NOT NULL + 唯一索引
    with op.batch_alter_table("mcp_access_keys") as batch_op:
        batch_op.alter_column("key_id", existing_type=sa.String(32), nullable=False)
    op.create_index("ix_mcp_access_keys_key_id", "mcp_access_keys", ["key_id"], unique=True)


def downgrade() -> None:
    # 回滚 mcp_access_keys
    op.drop_index("ix_mcp_access_keys_key_id", table_name="mcp_access_keys")
    with op.batch_alter_table("mcp_access_keys") as batch_op:
        batch_op.alter_column("user_id", existing_type=sa.Uuid(), nullable=False)
        batch_op.drop_column("key_id")

    # 回滚 output_tasks
    op.drop_table("output_tasks")

    # 回滚 l3_knowledge
    op.drop_table("l3_knowledge")
