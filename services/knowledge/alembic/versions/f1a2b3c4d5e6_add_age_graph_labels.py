"""add AGE graph vertex/edge labels for registry types and runtime grants

Revision ID: f1a2b3c4d5e6
Revises: e97ffda7c12c
Create Date: 2026-12-22
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

from alembic import op  # type: ignore[attr-defined]

revision: str = "f1a2b3c4d5e6"
down_revision: Union[str, None] = "e97ffda7c12c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 与 reqradar/knowledge_svc/knowledge/registry.py 保持同步
VERTEX_LABELS = [
    "ProjectProfile",
    "Requirement",
    "CodeSnippet",
    "Solution",
    "DesignIntent",
    "Decision",
    "Pitfall",
    "ModuleProfile",
    "Constraint",
    "Glossary",
    "Risk",
    "Incident",
]
EDGE_LABELS = [
    "implements",
    "depends_on",
    "realized_by",
    "embodies",
    "traces_to",
    "conflicts_with",
    "duplicates",
    "relates_to",
    "supersedes",
    "version_of",
    "described_by",
    "references",
    "derived_from",
    "impacts",
    "affects",
    "evolves_from",
    "mitigates",
    "violates",
    "corroborates",
]


def upgrade() -> None:
    op.execute("SET LOCAL search_path = ag_catalog, public, knowledge")
    v_labels = ", ".join(f"'{name}'" for name in VERTEX_LABELS)
    e_labels = ", ".join(f"'{name}'" for name in EDGE_LABELS)
    op.execute(
        f"""
DO $$
DECLARE
    lbl text;
    v_labels text[] := ARRAY[{v_labels}];
    e_labels text[] := ARRAY[{e_labels}];
BEGIN
    FOREACH lbl IN ARRAY v_labels LOOP
        IF NOT EXISTS (
            SELECT 1 FROM ag_catalog.ag_label l
            JOIN ag_catalog.ag_graph g ON g.graphid = l.graph
            WHERE g.name = 'reqradar_knowledge' AND l.name = lbl
        ) THEN
            PERFORM ag_catalog.create_vlabel('reqradar_knowledge'::cstring, lbl::cstring);
        END IF;
    END LOOP;
    FOREACH lbl IN ARRAY e_labels LOOP
        IF NOT EXISTS (
            SELECT 1 FROM ag_catalog.ag_label l
            JOIN ag_catalog.ag_graph g ON g.graphid = l.graph
            WHERE g.name = 'reqradar_knowledge' AND l.name = lbl
        ) THEN
            PERFORM ag_catalog.create_elabel('reqradar_knowledge'::cstring, lbl::cstring);
        END IF;
    END LOOP;
END $$;
        """
    )
    op.execute(
        """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'knowledge_runtime') THEN
        GRANT USAGE ON SCHEMA reqradar_knowledge TO knowledge_runtime;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA reqradar_knowledge TO knowledge_runtime;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA reqradar_knowledge TO knowledge_runtime;
    END IF;
END $$;
        """
    )


def downgrade() -> None:
    # AGE label 表与图数据保留（降级不物理删除图对象，避免破坏审计/历史）
    pass
