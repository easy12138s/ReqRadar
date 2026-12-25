"""add explicit trust governance columns to knowledge nodes and revisions

Revision ID: k9f1a2b3c4d5
Revises: d4e5f6a7b8c9
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa

from alembic import op  # type: ignore[attr-defined]

revision: str = "k9f1a2b3c4d5"
down_revision: Union[str, None] = "d4e5f6a7b8c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "knowledge_node",
        sa.Column(
            "provenance_type",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'ai_inferred'"),
        ),
        schema="knowledge",
    )
    op.add_column(
        "knowledge_node",
        sa.Column(
            "trust_level",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'candidate'"),
        ),
        schema="knowledge",
    )
    op.add_column(
        "knowledge_node",
        sa.Column(
            "impact_level",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'normal'"),
        ),
        schema="knowledge",
    )
    op.create_index(
        "idx_node_project_trust",
        "knowledge_node",
        ["project_id", "trust_level"],
        unique=False,
        schema="knowledge",
    )
    op.create_check_constraint(
        "ck_node_provenance_type",
        "knowledge_node",
        "provenance_type IN ('code_fact','document_fact','human_confirmed','ai_inferred')",
        schema="knowledge",
    )
    op.create_check_constraint(
        "ck_node_trust_level",
        "knowledge_node",
        "trust_level IN ('verified','sourced','candidate','needs_review')",
        schema="knowledge",
    )
    op.create_check_constraint(
        "ck_node_impact_level",
        "knowledge_node",
        "impact_level IN ('normal','important','critical')",
        schema="knowledge",
    )

    # 修正历史错误数据：旧规则曾把 origin=import 标记为 human_verified=true
    op.execute(
        """
        UPDATE knowledge.knowledge_node
        SET quality = jsonb_set(COALESCE(quality, '{}'::jsonb), '{human_verified}', 'false'::jsonb)
        WHERE source->>'origin' = 'import'
          AND quality->>'human_verified' = 'true'
          AND COALESCE((quality->>'verification_count')::int, 0) = 0
          AND COALESCE(quality->>'last_verified_by', '') = ''
        """
    )
    op.add_column(
        "knowledge_node_revision",
        sa.Column(
            "provenance_type",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'ai_inferred'"),
        ),
        schema="knowledge",
    )
    op.add_column(
        "knowledge_node_revision",
        sa.Column(
            "trust_level",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'candidate'"),
        ),
        schema="knowledge",
    )
    op.add_column(
        "knowledge_node_revision",
        sa.Column(
            "impact_level",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'normal'"),
        ),
        schema="knowledge",
    )


def downgrade() -> None:
    op.drop_column("knowledge_node_revision", "impact_level", schema="knowledge")
    op.drop_column("knowledge_node_revision", "trust_level", schema="knowledge")
    op.drop_column("knowledge_node_revision", "provenance_type", schema="knowledge")
    op.drop_constraint("ck_node_impact_level", "knowledge_node", type_="check", schema="knowledge")
    op.drop_constraint("ck_node_trust_level", "knowledge_node", type_="check", schema="knowledge")
    op.drop_constraint(
        "ck_node_provenance_type", "knowledge_node", type_="check", schema="knowledge"
    )
    op.drop_index("idx_node_project_trust", table_name="knowledge_node", schema="knowledge")
    op.drop_column("knowledge_node", "impact_level", schema="knowledge")
    op.drop_column("knowledge_node", "trust_level", schema="knowledge")
    op.drop_column("knowledge_node", "provenance_type", schema="knowledge")
