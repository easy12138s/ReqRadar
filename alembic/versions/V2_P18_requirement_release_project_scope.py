"""scope requirement release version uniqueness by project

Revision ID: b5c6d7e8f9a0
Revises: a4b5c6d7e8f9
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

from alembic import op  # type: ignore[attr-defined]

revision: str = "b5c6d7e8f9a0"
down_revision: Union[str, None] = "a4b5c6d7e8f9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint(
        "uq_requirement_release_code_version",
        "requirement_releases",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_requirement_release_code_version",
        "requirement_releases",
        ["project_id", "release_code", "version"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_requirement_release_code_version",
        "requirement_releases",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_requirement_release_code_version",
        "requirement_releases",
        ["release_code", "version"],
    )
