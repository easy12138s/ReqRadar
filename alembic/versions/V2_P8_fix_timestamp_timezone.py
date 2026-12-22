"""V2 P8: 统一遗留表时间列为 timezone-aware（timestamptz）。

修复 asyncpg 在写入 utc_now() 的 aware datetime 到 TIMESTAMP WITHOUT TIME ZONE
列时报错 ``can't subtract offset-naive and offset-aware datetimes``（如 requirement_releases）。

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-15
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op

revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "c3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 表 -> 需要改为 timestamptz 的列
_COLUMNS: dict[str, list[str]] = {
    "requirement_releases": ["published_at", "archived_at", "created_at", "updated_at"],
    "mcp_access_keys": ["last_used_at", "revoked_at", "created_at"],
    "mcp_tool_calls": ["created_at"],
    "pending_changes": ["created_at", "resolved_at"],
    "synonym_mappings": ["created_at", "updated_at"],
    "report_versions": ["created_at"],
    "report_chats": ["created_at"],
    "llm_call_logs": ["created_at"],
    "analysis_tasks": ["started_at", "completed_at"],
}


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        # SQLite 不区分 timezone，且不支持 ALTER COLUMN TYPE
        return
    for table, columns in _COLUMNS.items():
        for column in columns:
            op.alter_column(
                table,
                column,
                type_=sa.DateTime(timezone=True),
                postgresql_using=f"{column} AT TIME ZONE 'UTC'",
                existing_nullable=True,
            )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table, columns in _COLUMNS.items():
        for column in columns:
            op.alter_column(
                table,
                column,
                type_=sa.DateTime(timezone=False),
                postgresql_using=f"{column} AT TIME ZONE 'UTC'",
                existing_nullable=True,
            )
