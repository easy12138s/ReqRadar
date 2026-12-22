"""add runtime wiki tables and checkpoint wiki_revision (P3 runtime wiki)

Revision ID: a1b2c3d4e5f6
Revises: f6a7b8c9d0e1
Create Date: 2026-12-22
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, None] = "f6a7b8c9d0e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "runtime_wikis",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Uuid(),
            sa.ForeignKey("cognitive_sessions.session_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("revision", sa.Integer(), server_default="0", nullable=False),
        sa.Column("content", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.UniqueConstraint("session_id", name="uq_runtime_wikis_session_id"),
    )
    op.create_index("ix_runtime_wikis_session_id", "runtime_wikis", ["session_id"], unique=True)
    op.create_index("ix_runtime_wikis_project_id", "runtime_wikis", ["project_id"])

    op.create_table(
        "runtime_wiki_entries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "wiki_id",
            sa.Uuid(),
            sa.ForeignKey("runtime_wikis.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("section", sa.String(128), nullable=False),
        sa.Column("key", sa.String(256), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("tags", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("source_refs", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("confidence", sa.Float(), server_default="0.5", nullable=False),
        sa.Column("status", sa.String(20), server_default="active", nullable=False),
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
        sa.UniqueConstraint("wiki_id", "section", "key", name="uq_runtime_wiki_entry_key"),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name="ck_runtime_wiki_confidence"
        ),
    )
    op.create_index("ix_runtime_wiki_entries_wiki_id", "runtime_wiki_entries", ["wiki_id"])

    op.create_table(
        "runtime_wiki_revisions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "wiki_id",
            sa.Uuid(),
            sa.ForeignKey("runtime_wikis.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("snapshot", sa.JSON(), server_default="{}", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.UniqueConstraint("wiki_id", "revision", name="uq_runtime_wiki_revision"),
    )
    op.create_index("ix_runtime_wiki_revisions_wiki_id", "runtime_wiki_revisions", ["wiki_id"])

    with op.batch_alter_table("checkpoints") as batch_op:
        batch_op.add_column(
            sa.Column("wiki_revision", sa.Integer(), server_default="0", nullable=False)
        )


def downgrade() -> None:
    with op.batch_alter_table("checkpoints") as batch_op:
        batch_op.drop_column("wiki_revision")
    op.drop_index("ix_runtime_wiki_revisions_wiki_id", table_name="runtime_wiki_revisions")
    op.drop_table("runtime_wiki_revisions")
    op.drop_index("ix_runtime_wiki_entries_wiki_id", table_name="runtime_wiki_entries")
    op.drop_table("runtime_wiki_entries")
    op.drop_index("ix_runtime_wikis_project_id", table_name="runtime_wikis")
    op.drop_index("ix_runtime_wikis_session_id", table_name="runtime_wikis")
    op.drop_table("runtime_wikis")
