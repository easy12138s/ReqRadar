"""add cognition_watermark (P3 gate)

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op  # type: ignore[attr-defined]

revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "c3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "cognition_watermark",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("revision_seq", sa.BigInteger(), nullable=False),
        sa.Column(
            "source_revisions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("indexed_revision", sa.String(length=64), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="knowledge",
    )
    op.create_index(
        "idx_cognition_watermark_project_created",
        "cognition_watermark",
        ["project_id", "created_at"],
        unique=False,
        schema="knowledge",
    )


def downgrade() -> None:
    op.drop_index(
        "idx_cognition_watermark_project_created",
        table_name="cognition_watermark",
        schema="knowledge",
    )
    op.drop_table("cognition_watermark", schema="knowledge")
