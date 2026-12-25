"""evaluation center: isolated benchmark task and run tables

Revision ID: a4b5c6d7e8f9
Revises: f3b4c5d6e7f8
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op  # type: ignore[attr-defined]

revision: str = "a4b5c6d7e8f9"
down_revision: Union[str, None] = "f3b4c5d6e7f8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "evaluation_task",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("task_key", sa.String(length=100), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("difficulty", sa.String(length=16), server_default="medium", nullable=False),
        sa.Column("split", sa.String(length=16), server_default="dev", nullable=False),
        sa.Column("status", sa.String(length=16), server_default="draft", nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("repo_scope", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("snapshot_ref", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("source_provenance", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("gold_items", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("negative_examples", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("rubric", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("exclusion_list", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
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
        sa.UniqueConstraint("project_id", "task_key", name="uq_evaluation_task_key"),
        sa.CheckConstraint("split IN ('dev', 'holdout')", name="ck_evaluation_task_split"),
        sa.CheckConstraint(
            "status IN ('draft', 'reviewed', 'locked')", name="ck_evaluation_task_status"
        ),
    )
    op.create_index("ix_evaluation_task_project_id", "evaluation_task", ["project_id"])
    op.create_index(
        "ix_evaluation_task_project_split", "evaluation_task", ["project_id", "split"]
    )

    op.create_table(
        "evaluation_run",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey("evaluation_task.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("arm", sa.String(length=8), nullable=False),
        sa.Column("repeat_index", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status", sa.String(length=16), server_default="succeeded", nullable=False),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("harness_version", sa.String(length=64), nullable=True),
        sa.Column("config", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("output", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("trace", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("duration_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("score", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("arm IN ('A', 'B', 'C')", name="ck_evaluation_run_arm"),
    )
    op.create_index("ix_evaluation_run_project_id", "evaluation_run", ["project_id"])
    op.create_index("ix_evaluation_run_task_id", "evaluation_run", ["task_id"])
    op.create_index("ix_evaluation_run_project_arm", "evaluation_run", ["project_id", "arm"])


def downgrade() -> None:
    op.drop_table("evaluation_run")
    op.drop_table("evaluation_task")
