"""add knowledge_outbox table (P0-B outbox skeleton).

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-22
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op

revision: str = "e5f6a7b8c9d0"
down_revision: Union[str, None] = "d4e5f6a7b8c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "knowledge_outbox",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("operation_id", sa.String(128), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            "status IN ('pending','processing','delivered','dead_letter')",
            name="ck_knowledge_outbox_status",
        ),
        sa.UniqueConstraint("operation_id", name="uq_knowledge_outbox_operation_id"),
    )
    op.create_index("ix_knowledge_outbox_project_id", "knowledge_outbox", ["project_id"])
    op.create_index("ix_knowledge_outbox_session_id", "knowledge_outbox", ["session_id"])
    op.create_index(
        "ix_knowledge_outbox_status_retry", "knowledge_outbox", ["status", "next_retry_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_knowledge_outbox_status_retry", table_name="knowledge_outbox")
    op.drop_index("ix_knowledge_outbox_session_id", table_name="knowledge_outbox")
    op.drop_index("ix_knowledge_outbox_project_id", table_name="knowledge_outbox")
    op.drop_table("knowledge_outbox")
