"""extend mcp_tool_calls with outcome, trace, response size and telemetry detail

Revision ID: e2f3a4b5c6d7
Revises: d1e2f3a4b5c6
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op  # type: ignore[attr-defined]

revision: str = "e2f3a4b5c6d7"
down_revision: Union[str, None] = "d1e2f3a4b5c6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("projects") as batch_op:
        batch_op.add_column(sa.Column("indexed_revision", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("index_metadata", sa.JSON(), nullable=True))

    with op.batch_alter_table("mcp_tool_calls") as batch_op:
        batch_op.add_column(sa.Column("project_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("trace_id", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("outcome", sa.String(length=16), server_default="success", nullable=False)
        )
        batch_op.add_column(
            sa.Column("response_chars", sa.Integer(), server_default="0", nullable=False)
        )
        batch_op.add_column(
            sa.Column("returned_count", sa.Integer(), server_default="0", nullable=False)
        )
        batch_op.add_column(sa.Column("degraded_reason", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("detail", sa.JSON(), server_default="{}", nullable=False))
        batch_op.add_column(sa.Column("error_code", sa.String(length=64), nullable=True))
        batch_op.create_foreign_key(
            "fk_mcp_tool_calls_project_id",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_mcp_tool_calls_project_id", ["project_id"], unique=False)
        batch_op.create_index("ix_mcp_tool_calls_trace_id", ["trace_id"], unique=False)
        batch_op.create_index("ix_mcp_tool_calls_created_at", ["created_at"], unique=False)
        batch_op.create_index(
            "ix_mcp_tool_calls_tool_created", ["tool_name", "created_at"], unique=False
        )
        batch_op.create_index(
            "ix_mcp_tool_calls_outcome_created", ["outcome", "created_at"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("mcp_tool_calls") as batch_op:
        batch_op.drop_index("ix_mcp_tool_calls_outcome_created")
        batch_op.drop_index("ix_mcp_tool_calls_tool_created")
        batch_op.drop_index("ix_mcp_tool_calls_created_at")
        batch_op.drop_index("ix_mcp_tool_calls_trace_id")
        batch_op.drop_index("ix_mcp_tool_calls_project_id")
        batch_op.drop_constraint("fk_mcp_tool_calls_project_id", type_="foreignkey")
        batch_op.drop_column("error_code")
        batch_op.drop_column("detail")
        batch_op.drop_column("degraded_reason")
        batch_op.drop_column("returned_count")
        batch_op.drop_column("response_chars")
        batch_op.drop_column("outcome")
        batch_op.drop_column("trace_id")
        batch_op.drop_column("project_id")

    with op.batch_alter_table("projects") as batch_op:
        batch_op.drop_column("index_metadata")
        batch_op.drop_column("indexed_revision")
