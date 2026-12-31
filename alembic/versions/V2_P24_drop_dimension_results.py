"""drop deprecated dimension_results table

Revision ID: c4d5e6f7a8b9
Revises: b3c4d5e6f7a8
Create Date: 2026-12-31
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op  # type: ignore[attr-defined]

revision: str = "c4d5e6f7a8b9"
down_revision: Union[str, None] = "b3c4d5e6f7a8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if "dimension_results" in sa.inspect(bind).get_table_names():
        op.drop_table("dimension_results")


def downgrade() -> None:
    bind = op.get_bind()
    if "dimension_results" in sa.inspect(bind).get_table_names():
        return
    op.create_table(
        "dimension_results",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Uuid(),
            sa.ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("dimension_id", sa.String(32), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="not_started"),
        sa.Column("risk_level", sa.String(20), nullable=False, server_default="none"),
        sa.Column("evidence_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("detail", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("session_id", "dimension_id", name="uq_dimension_session_id"),
    )
    op.create_index("idx_dimension_session_id", "dimension_results", ["session_id"])
    op.create_index("idx_dimension_status", "dimension_results", ["status"])
    op.create_index("idx_dimension_risk_level", "dimension_results", ["risk_level"])
    op.create_index("idx_dimension_dimension_id", "dimension_results", ["dimension_id"])
