"""fix evidence_records content type and allow TOOL source_context_kind

背景：ORM EvidenceRecord.content 为 Text，RunExecutor 写入最长 20000 字符工具输出；
但早期 V2_P1 迁移把 content 建为 varchar(200)，且 ck_evidence_context_kind 未包含 'TOOL'，
导致 PostgreSQL 生产环境任何工具输出落库都会因列宽或 CHECK 约束失败而回滚（SQLite 测试不暴露）。

Revision ID: d5e6f7a8b9c0
Revises: c4d5e6f7a8b9
Create Date: 2027-01-01
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op  # type: ignore[attr-defined]

revision: str = "d5e6f7a8b9c0"
down_revision: Union[str, None] = "c4d5e6f7a8b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OLD_CONTEXT_KINDS = ("SOURCE_CODE", "REQUIREMENT", "ARCH_DOC", "GIT_HISTORY", "MEMORY", "INFERRED_KNOWLEDGE")
_NEW_CONTEXT_KINDS = _OLD_CONTEXT_KINDS + ("TOOL",)


def _in_sql(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    if dialect == "postgresql":
        # PostgreSQL VARCHAR(n) -> TEXT 为元数据级修改，不重写表数据
        op.alter_column("evidence_records", "content", existing_type=sa.String(200), type_=sa.Text(), existing_nullable=False)
        constraints = {
            c["name"]
            for c in sa.inspect(bind).get_check_constraints("evidence_records")
            if c.get("name")
        }
        if "ck_evidence_context_kind" in constraints:
            op.drop_constraint("ck_evidence_context_kind", "evidence_records", type_="check")
        op.create_check_constraint(
            "ck_evidence_context_kind",
            "evidence_records",
            _in_sql("source_context_kind", _NEW_CONTEXT_KINDS),
        )
    elif dialect != "sqlite":
        with op.batch_alter_table("evidence_records") as batch:
            batch.alter_column("content", existing_type=sa.String(200), type_=sa.Text(), existing_nullable=False)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        constraints = {
            c["name"]
            for c in sa.inspect(bind).get_check_constraints("evidence_records")
            if c.get("name")
        }
        if "ck_evidence_context_kind" in constraints:
            op.drop_constraint("ck_evidence_context_kind", "evidence_records", type_="check")
        op.create_check_constraint(
            "ck_evidence_context_kind",
            "evidence_records",
            _in_sql("source_context_kind", _OLD_CONTEXT_KINDS),
        )
        op.alter_column("evidence_records", "content", existing_type=sa.Text(), type_=sa.String(200), existing_nullable=False)
