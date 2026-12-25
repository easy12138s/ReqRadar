"""cognition foundation: project sources, build tasks, operation audit and L1 link metadata

Revision ID: f3b4c5d6e7f8
Revises: e2f3a4b5c6d7
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op  # type: ignore[attr-defined]

revision: str = "f3b4c5d6e7f8"
down_revision: Union[str, None] = "e2f3a4b5c6d7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "project_sources",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_key", sa.String(length=100), nullable=False),
        sa.Column("source_type", sa.String(length=20), nullable=False),
        sa.Column("location", sa.String(length=1000), nullable=True),
        sa.Column("branch", sa.String(length=200), nullable=True),
        sa.Column("pinned_commit", sa.String(length=64), nullable=True),
        sa.Column("include_patterns", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("exclude_patterns", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("index_git", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_indexed_commit", sa.String(length=64), nullable=True),
        sa.Column("last_indexed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.UniqueConstraint("project_id", "source_key", name="uq_project_sources_key"),
        sa.CheckConstraint(
            "source_type IN ('git', 'local', 'upload')",
            name="ck_project_sources_type",
        ),
    )
    op.create_index("ix_project_sources_project_id", "project_sources", ["project_id"])

    op.create_table(
        "cognition_build_task",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("task_type", sa.String(length=32), server_default="cognition_build"),
        sa.Column("trigger", sa.String(length=32), server_default="manual"),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("current_step", sa.String(length=50), nullable=True),
        sa.Column("options", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("stats", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("warnings", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("actor", sa.String(length=128), nullable=True),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'cancelled')",
            name="ck_cognition_build_task_status",
        ),
        sa.UniqueConstraint(
            "project_id", "idempotency_key", name="uq_cognition_build_task_idempotency"
        ),
    )
    op.create_index(
        "ix_cognition_build_task_project_id", "cognition_build_task", ["project_id"]
    )
    op.create_index(
        "ix_cognition_build_task_project_created",
        "cognition_build_task",
        ["project_id", "created_at"],
    )
    op.create_index("ix_cognition_build_task_status", "cognition_build_task", ["status"])

    op.create_table(
        "cognition_build_step",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey("cognition_build_task.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("step_key", sa.String(length=50), nullable=False),
        sa.Column("step_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("total", sa.Integer(), server_default="0", nullable=False),
        sa.Column("processed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("stats", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("warnings", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'skipped', 'cancelled')",
            name="ck_cognition_build_step_status",
        ),
        sa.UniqueConstraint("task_id", "step_key", name="uq_cognition_build_step_key"),
    )
    op.create_index("ix_cognition_build_step_task_id", "cognition_build_step", ["task_id"])

    op.create_table(
        "operation_audit_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("actor", sa.String(length=128), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.String(length=128), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("detail", sa.JSON(), server_default="{}", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_operation_audit_log_project_id", "operation_audit_log", ["project_id"]
    )
    op.create_index("ix_operation_audit_log_task_id", "operation_audit_log", ["task_id"])
    op.create_index(
        "ix_operation_audit_project_created",
        "operation_audit_log",
        ["project_id", "created_at"],
    )
    op.create_index(
        "ix_operation_audit_action_created", "operation_audit_log", ["action", "created_at"]
    )

    with op.batch_alter_table("code_modules") as batch_op:
        batch_op.add_column(sa.Column("source_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("content_hash", sa.String(length=64), nullable=True))
        batch_op.create_foreign_key(
            "fk_code_modules_source_id",
            "project_sources",
            ["source_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_code_modules_source_id", ["source_id"], unique=False)

    # 去重历史重复边（若存在），确保唯一约束可安全创建
    op.execute(
        """
        DELETE FROM code_dependencies a
        USING code_dependencies b
        WHERE a.project_id = b.project_id
          AND a.source_module_id = b.source_module_id
          AND a.target_module_id = b.target_module_id
          AND a.dep_type = b.dep_type
          AND a.id > b.id
        """
    )
    with op.batch_alter_table("code_dependencies") as batch_op:
        batch_op.add_column(
            sa.Column("confidence", sa.Float(), server_default="0.7", nullable=False)
        )
        batch_op.add_column(
            sa.Column("evidence", sa.JSON(), server_default="{}", nullable=False)
        )
        batch_op.add_column(sa.Column("rule_version", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            )
        )
        batch_op.create_unique_constraint(
            "uq_code_deps_edge",
            ["project_id", "source_module_id", "target_module_id", "dep_type"],
        )

    with op.batch_alter_table("git_commits") as batch_op:
        batch_op.add_column(sa.Column("source_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            "fk_git_commits_source_id",
            "project_sources",
            ["source_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_git_commits_source_id", ["source_id"], unique=False)
    op.drop_index("idx_git_commits_hash", table_name="git_commits")
    op.create_unique_constraint(
        "uq_git_commits_project_source_hash",
        "git_commits",
        ["project_id", "source_id", "commit_hash"],
    )
    # 与 V2_P1 索引等价，改名为 ORM 声明名称，避免保留两套冗余索引
    op.drop_index("idx_git_commits_project", table_name="git_commits")
    op.drop_index("idx_git_commits_author", table_name="git_commits")
    op.create_index(
        "idx_git_commits_project_committed", "git_commits", ["project_id", "committed_at"]
    )
    op.create_index("idx_git_commits_project_author", "git_commits", ["project_id", "author"])

    with op.batch_alter_table("requirement_code_links") as batch_op:
        batch_op.add_column(sa.Column("requirement_node_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("requirement_key", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("evidence_json", sa.JSON(), server_default="{}", nullable=False)
        )
        batch_op.add_column(sa.Column("rule_version", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            )
        )
        batch_op.create_index(
            "ix_requirement_code_links_requirement_node_id",
            ["requirement_node_id"],
            unique=False,
        )
        batch_op.create_index(
            "ix_requirement_code_links_requirement_key",
            ["requirement_key"],
            unique=False,
        )
    op.create_index(
        "idx_req_code_links_requirement_node",
        "requirement_code_links",
        ["project_id", "requirement_node_id"],
    )
    op.create_index(
        "idx_req_code_links_requirement_key",
        "requirement_code_links",
        ["project_id", "requirement_key"],
    )


def downgrade() -> None:
    op.drop_index("idx_req_code_links_requirement_key", table_name="requirement_code_links")
    op.drop_index("idx_req_code_links_requirement_node", table_name="requirement_code_links")
    with op.batch_alter_table("requirement_code_links") as batch_op:
        batch_op.drop_index("ix_requirement_code_links_requirement_key")
        batch_op.drop_index("ix_requirement_code_links_requirement_node_id")
        batch_op.drop_column("updated_at")
        batch_op.drop_column("rule_version")
        batch_op.drop_column("evidence_json")
        batch_op.drop_column("requirement_key")
        batch_op.drop_column("requirement_node_id")

    op.drop_index("idx_git_commits_project_author", table_name="git_commits")
    op.drop_index("idx_git_commits_project_committed", table_name="git_commits")
    op.create_index("idx_git_commits_project", "git_commits", ["project_id", "committed_at"])
    op.create_index("idx_git_commits_author", "git_commits", ["project_id", "author"])
    op.drop_constraint(
        "uq_git_commits_project_source_hash", "git_commits", type_="unique"
    )
    op.create_index(
        "idx_git_commits_hash", "git_commits", ["project_id", "commit_hash"], unique=True
    )
    with op.batch_alter_table("git_commits") as batch_op:
        batch_op.drop_index("ix_git_commits_source_id")
        batch_op.drop_constraint("fk_git_commits_source_id", type_="foreignkey")
        batch_op.drop_column("source_id")

    with op.batch_alter_table("code_dependencies") as batch_op:
        batch_op.drop_constraint("uq_code_deps_edge", type_="unique")
        batch_op.drop_column("updated_at")
        batch_op.drop_column("rule_version")
        batch_op.drop_column("evidence")
        batch_op.drop_column("confidence")

    with op.batch_alter_table("code_modules") as batch_op:
        batch_op.drop_index("ix_code_modules_source_id")
        batch_op.drop_constraint("fk_code_modules_source_id", type_="foreignkey")
        batch_op.drop_column("content_hash")
        batch_op.drop_column("source_id")

    op.drop_table("operation_audit_log")
    op.drop_table("cognition_build_step")
    op.drop_table("cognition_build_task")
    op.drop_table("project_sources")
