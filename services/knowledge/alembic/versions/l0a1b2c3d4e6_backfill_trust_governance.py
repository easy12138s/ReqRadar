"""backfill provenance, trust and impact columns for existing knowledge nodes

Revision ID: l0a1b2c3d4e6
Revises: k9f1a2b3c4d5
Create Date: 2026-12-28
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

from alembic import op  # type: ignore[attr-defined]

revision: str = "l0a1b2c3d4e6"
down_revision: Union[str, None] = "k9f1a2b3c4d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_HUMAN_VERIFIED = """
(
  quality->'human_verified' = 'true'::jsonb
  AND (
    COALESCE(source->>'origin', '') <> 'import'
    OR CASE
         WHEN COALESCE(quality->>'verification_count', '') ~ '^[0-9]+$'
         THEN (quality->>'verification_count')::int ELSE 0 END > 0
    OR btrim(COALESCE(quality->>'last_verified_by', '')) <> ''
  )
)
"""

_EXPR = f"""
CASE
  WHEN {_HUMAN_VERIFIED} THEN 'human_confirmed'
  WHEN source->>'origin' = 'user' THEN 'human_confirmed'
  WHEN source->>'origin' IN ('import', 'approved-pipeline') THEN 'document_fact'
  WHEN source->>'origin' = 'scan' THEN 'code_fact'
  ELSE 'ai_inferred'
END
"""

_HAS_EVIDENCE = """
(
  (jsonb_typeof(COALESCE(source->'evidence', 'null'::jsonb)) = 'array'
   AND EXISTS (
     SELECT 1
     FROM jsonb_array_elements(
       CASE WHEN jsonb_typeof(COALESCE(source->'evidence', 'null'::jsonb)) = 'array'
            THEN source->'evidence' ELSE '[]'::jsonb END
     ) AS ev
     WHERE jsonb_typeof(ev) = 'object' AND ev <> '{}'::jsonb
   ))
  OR (jsonb_typeof(COALESCE(source->'evidence', 'null'::jsonb)) NOT IN ('array', 'null')
      AND COALESCE(source->'evidence', 'null'::jsonb)
          NOT IN ('null'::jsonb, '""'::jsonb, '{}'::jsonb))
  OR (jsonb_typeof(COALESCE(source->'code_ref', 'null'::jsonb)) = 'object'
      AND COALESCE(source->'code_ref', '{}'::jsonb) <> '{}'::jsonb)
  OR (jsonb_typeof(COALESCE(source->'code_refs', 'null'::jsonb)) = 'array'
      AND EXISTS (
        SELECT 1 FROM jsonb_array_elements(
          CASE WHEN jsonb_typeof(COALESCE(source->'code_refs', 'null'::jsonb)) = 'array'
               THEN source->'code_refs' ELSE '[]'::jsonb END
        ) AS cr
        WHERE jsonb_typeof(cr) = 'object' AND cr <> '{}'::jsonb
      ))
  OR (jsonb_typeof(COALESCE(source->'doc_ref', 'null'::jsonb)) = 'object'
      AND COALESCE(source->'doc_ref', '{}'::jsonb) <> '{}'::jsonb)
  OR (jsonb_typeof(COALESCE(source->'doc_refs', 'null'::jsonb)) = 'array'
      AND EXISTS (
        SELECT 1 FROM jsonb_array_elements(
          CASE WHEN jsonb_typeof(COALESCE(source->'doc_refs', 'null'::jsonb)) = 'array'
               THEN source->'doc_refs' ELSE '[]'::jsonb END
        ) AS dr
        WHERE jsonb_typeof(dr) = 'object' AND dr <> '{}'::jsonb
      ))
  OR btrim(COALESCE(source->>'evidence_id', '')) <> ''
)
"""

_IMPACT = """
CASE
  WHEN type IN ('Constraint', 'Decision') THEN 'critical'
  WHEN type IN ('ProjectProfile', 'ModuleProfile') THEN 'important'
  WHEN type = 'Requirement'
       AND UPPER(COALESCE(properties->>'priority', '')) IN ('P0', 'P1') THEN 'important'
  WHEN type IN ('Risk', 'Pitfall', 'Incident')
       AND LOWER(COALESCE(properties->>'severity', ''))
           IN ('high', 'critical', 'p0', 'p1') THEN 'important'
  ELSE 'normal'
END
"""


def _backfill(table: str, *, with_node_type: bool = False) -> None:
    if with_node_type:
        source_sql = f"""
            SELECT
                r.id,
                COALESCE(n.type, '') AS type,
                r.properties,
                r.source,
                r.quality
            FROM knowledge.{table} AS r
            LEFT JOIN knowledge.knowledge_node AS n ON n.id = r.node_id
        """
    else:
        source_sql = f"""
            SELECT id, type, properties, source, quality
            FROM knowledge.{table}
        """
    op.execute(
        f"""
        WITH computed AS (
            SELECT
                id,
                ({_EXPR}) AS provenance_type,
                ({_IMPACT}) AS impact_level,
                ({_HUMAN_VERIFIED}) AS human_verified,
                ({_HAS_EVIDENCE}) AS has_evidence
            FROM ({source_sql}) AS base
        )
        UPDATE knowledge.{table} AS n
        SET provenance_type = c.provenance_type,
            impact_level = c.impact_level,
            trust_level = CASE
                WHEN c.human_verified THEN 'verified'
                WHEN c.impact_level IN ('important', 'critical')
                     AND NOT c.has_evidence THEN 'needs_review'
                WHEN c.provenance_type IN ('code_fact', 'document_fact')
                     AND c.has_evidence THEN 'sourced'
                ELSE 'candidate'
            END
        FROM computed AS c
        WHERE n.id = c.id
          AND (
            n.provenance_type IS DISTINCT FROM c.provenance_type
            OR n.impact_level IS DISTINCT FROM c.impact_level
            OR n.trust_level IS DISTINCT FROM (
              CASE
                WHEN c.human_verified THEN 'verified'
                WHEN c.impact_level IN ('important', 'critical')
                     AND NOT c.has_evidence THEN 'needs_review'
                WHEN c.provenance_type IN ('code_fact', 'document_fact')
                     AND c.has_evidence THEN 'sourced'
                ELSE 'candidate'
              END
            )
          )
        """
    )


def upgrade() -> None:
    _backfill("knowledge_node")
    _backfill("knowledge_node_revision", with_node_type=True)


def downgrade() -> None:
    # 回填是数据修复，不做破坏性回退；列本身由上一迁移管理。
    pass
