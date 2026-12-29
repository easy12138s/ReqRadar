"""add release_code to requirement_documents for stable requirement identity

Revision ID: d7e8f9a0b1c2
Revises: c6d7e8f9a0b1
Create Date: 2026-12-29
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op  # type: ignore[attr-defined]

revision: str = "d7e8f9a0b1c2"
down_revision: Union[str, None] = "c6d7e8f9a0b1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "requirement_documents",
        sa.Column("release_code", sa.String(length=100), nullable=True),
    )
    op.create_unique_constraint(
        "uq_requirement_document_project_release_code",
        "requirement_documents",
        ["project_id", "release_code"],
    )
    op.create_index(
        "ix_requirement_documents_project_release_code",
        "requirement_documents",
        ["project_id", "release_code"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_requirement_documents_project_release_code",
        table_name="requirement_documents",
    )
    op.drop_constraint(
        "uq_requirement_document_project_release_code",
        "requirement_documents",
        type_="unique",
    )
    op.drop_column("requirement_documents", "release_code")
