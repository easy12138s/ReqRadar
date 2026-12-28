"""add trigram indexes for code module lexical search

Revision ID: c6d7e8f9a0b1
Revises: b5c6d7e8f9a0
Create Date: 2026-12-28
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

from alembic import op  # type: ignore[attr-defined]

revision: str = "c6d7e8f9a0b1"
down_revision: Union[str, None] = "b5c6d7e8f9a0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEXES: tuple[tuple[str, str], ...] = (
    ("ix_code_modules_short_name_trgm", "short_name"),
    ("ix_code_modules_qualified_name_trgm", "qualified_name"),
    ("ix_code_modules_file_path_trgm", "file_path"),
    ("ix_code_modules_signature_trgm", "signature"),
    ("ix_code_modules_docstring_trgm", "docstring"),
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    for index_name, column in _INDEXES:
        op.execute(
            f"CREATE INDEX IF NOT EXISTS {index_name} "
            f"ON code_modules USING gin ({column} gin_trgm_ops) "
            "WHERE is_stale = false"
        )


def downgrade() -> None:
    for index_name, _column in _INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {index_name}")
