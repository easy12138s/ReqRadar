"""add model_signature to node_embedding for vector-space isolation

Revision ID: b7d8e9f0a1b2
Revises: a9c1d2e3f4a5
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op  # type: ignore[attr-defined]

revision: str = "b7d8e9f0a1b2"
down_revision: Union[str, None] = "a9c1d2e3f4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "node_embedding",
        sa.Column("model_signature", sa.String(length=256), nullable=True),
        schema="knowledge",
    )
    op.create_index(
        "idx_node_embedding_profile_signature",
        "node_embedding",
        ["profile_id", "model_signature"],
        unique=False,
        schema="knowledge",
    )


def downgrade() -> None:
    op.drop_index(
        "idx_node_embedding_profile_signature", table_name="node_embedding", schema="knowledge"
    )
    op.drop_column("node_embedding", "model_signature", schema="knowledge")
