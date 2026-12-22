"""P4 vector pipeline: rebuild chunks/code_modules vector(1024) ip_ops + metadata columns

Revision ID: a7b8c9d0e1f2
Revises: b2c3d4e5f6a7
Create Date: 2026-12-22

开发期无存量数据：按共享 embedding profile 默认维度 1024 重建 embedding_vector，
HNSW 索引切换为 vector_ip_ops（归一化向量内积=余弦），并补充 embedding_model/
embedding_signature 元数据列避免 profile 切换混用向量。
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op

revision: str = "a7b8c9d0e1f2"
down_revision: Union[str, None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

VECTOR_DIMENSION = 1024


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    for table in ("chunks", "code_modules"):
        with op.batch_alter_table(table) as batch_op:
            batch_op.add_column(sa.Column("embedding_model", sa.String(128), nullable=True))
            batch_op.add_column(
                sa.Column("embedding_signature", sa.String(256), nullable=True)
            )

    if not _is_postgres():
        return

    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    for table, index_name in (
        ("chunks", "idx_chunks_hnsw"),
        ("code_modules", "idx_code_modules_hnsw"),
    ):
        op.execute(f"DROP INDEX IF EXISTS {index_name}")
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS embedding_vector")
        op.execute(
            f"ALTER TABLE {table} ADD COLUMN embedding_vector vector({VECTOR_DIMENSION})"
        )
        op.execute(
            f"CREATE INDEX {index_name} ON {table} "
            f"USING hnsw (embedding_vector vector_ip_ops) WITH (m = 16, ef_construction = 64)"
        )


def downgrade() -> None:
    if _is_postgres():
        for table, index_name in (
            ("chunks", "idx_chunks_hnsw"),
            ("code_modules", "idx_code_modules_hnsw"),
        ):
            op.execute(f"DROP INDEX IF EXISTS {index_name}")
            op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS embedding_vector")
            op.execute(
                f"ALTER TABLE {table} ADD COLUMN embedding_vector vector(384)"
            )
            op.execute(
                f"CREATE INDEX {index_name} ON {table} "
                f"USING hnsw (embedding_vector vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
            )

    for table in ("chunks", "code_modules"):
        with op.batch_alter_table(table) as batch_op:
            batch_op.drop_column("embedding_signature")
            batch_op.drop_column("embedding_model")
