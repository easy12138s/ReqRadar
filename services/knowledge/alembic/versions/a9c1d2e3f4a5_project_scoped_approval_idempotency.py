"""scope approval idempotency key by project

Revision ID: a9c1d2e3f4a5
Revises: f1a2b3c4d5e6
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

from alembic import op  # type: ignore[attr-defined]

revision: str = "a9c1d2e3f4a5"
down_revision: Union[str, None] = "f1a2b3c4d5e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint(
        "uq_approval_batch_idempotency", "approval_batch", schema="knowledge", type_="unique"
    )
    op.create_unique_constraint(
        "uq_approval_batch_idempotency",
        "approval_batch",
        ["project_id", "submitted_by", "batch_type", "operation_id"],
        schema="knowledge",
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_approval_batch_idempotency", "approval_batch", schema="knowledge", type_="unique"
    )
    op.create_unique_constraint(
        "uq_approval_batch_idempotency",
        "approval_batch",
        ["submitted_by", "batch_type", "operation_id"],
        schema="knowledge",
    )
