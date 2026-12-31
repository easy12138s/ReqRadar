"""extend analysis_run_record task_type check for analysis v1.3 task types

Revision ID: b3c4d5e6f7a8
Revises: a2b3c4d5e6f7
Create Date: 2026-12-31
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op  # type: ignore[attr-defined]

revision: str = "b3c4d5e6f7a8"
down_revision: Union[str, None] = "a2b3c4d5e6f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_TASK_TYPES = (
    "requirement_analysis",
    "primary_analysis",
    "report_generation",
    "conversation_intent",
    "conversation_reply",
    "report_review",
    "review_quality",
    "wiki_organize",
    "knowledge_candidate_detection",
    "auxiliary_retrieval",
    "auxiliary_summary",
    "auxiliary_wiki",
    "capability_test",
    "connection_test",
)
OLD_TASK_TYPES = (
    "requirement_analysis",
    "report_generation",
    "capability_test",
    "connection_test",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.drop_constraint("ck_analysis_run_task_type", "analysis_run_record", type_="check")
        values = ", ".join(f"'{t}'" for t in NEW_TASK_TYPES)
        op.create_check_constraint(
            "ck_analysis_run_task_type",
            "analysis_run_record",
            f"task_type IN ({values})",
        )
    else:
        # SQLite 无法直接修改 CHECK，使用 batch 重建表
        with op.batch_alter_table("analysis_run_record", recreate="always") as batch_op:
            batch_op.drop_constraint("ck_analysis_run_task_type", type_="check")
            values = ", ".join(f"'{t}'" for t in NEW_TASK_TYPES)
            batch_op.create_check_constraint(
                "ck_analysis_run_task_type",
                f"task_type IN ({values})",
            )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.drop_constraint("ck_analysis_run_task_type", "analysis_run_record", type_="check")
        values = ", ".join(f"'{t}'" for t in OLD_TASK_TYPES)
        op.create_check_constraint(
            "ck_analysis_run_task_type",
            "analysis_run_record",
            f"task_type IN ({values})",
        )
    else:
        with op.batch_alter_table("analysis_run_record", recreate="always") as batch_op:
            batch_op.drop_constraint("ck_analysis_run_task_type", type_="check")
            values = ", ".join(f"'{t}'" for t in OLD_TASK_TYPES)
            batch_op.create_check_constraint(
                "ck_analysis_run_task_type",
                f"task_type IN ({values})",
            )
