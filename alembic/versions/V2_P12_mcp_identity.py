"""bind MCP access keys to project/role and add audit request_id

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-12-22
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op

revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("mcp_access_keys") as batch_op:
        batch_op.add_column(sa.Column("project_id", sa.Uuid(), nullable=True))
        batch_op.add_column(
            sa.Column("role", sa.String(16), server_default="dev", nullable=False)
        )
        batch_op.create_foreign_key(
            "fk_mcp_access_keys_project_id",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_mcp_access_keys_project_id", ["project_id"])

    with op.batch_alter_table("mcp_tool_calls") as batch_op:
        batch_op.add_column(sa.Column("request_id", sa.String(64), nullable=True))
        batch_op.create_index("ix_mcp_tool_calls_request_id", ["request_id"])


def downgrade() -> None:
    with op.batch_alter_table("mcp_tool_calls") as batch_op:
        batch_op.drop_index("ix_mcp_tool_calls_request_id")
        batch_op.drop_column("request_id")
    with op.batch_alter_table("mcp_access_keys") as batch_op:
        batch_op.drop_index("ix_mcp_access_keys_project_id")
        batch_op.drop_constraint("fk_mcp_access_keys_project_id", type_="foreignkey")
        batch_op.drop_column("role")
        batch_op.drop_column("project_id")
