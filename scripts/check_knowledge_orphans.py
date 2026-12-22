#!/usr/bin/env python3
"""知识域孤儿数据检查/修复脚本（P5 运维）。

检查：
- knowledge.knowledge_node 中仍为 approved 但所属项目不存在/已停用的节点；
- public.runtime_wikis / knowledge_outbox 中项目不存在/已停用的孤儿行。

用法：
  python scripts/check_knowledge_orphans.py [--dsn DSN] [--fix] [--json]

--fix 仅软归档孤儿知识节点（status=archived, is_deleted=true，保留审计/关系），
不物理删除知识历史；并写入 knowledge.audit_log(action=archive_project_orphan)。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any


def _normalize_dsn(dsn: str) -> str:
    return (
        dsn.replace("postgresql+psycopg_async://", "postgresql://")
        .replace("postgresql+asyncpg://", "postgresql://")
        .replace("postgres://", "postgresql://")
    )


def _default_dsn() -> str:
    return (
        os.environ.get("KNOWLEDGE_ADMIN_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or "postgresql://reqradar:reqradar_dev@localhost:5432/reqradar"
    )


def _scalar(cur, sql: str) -> int:
    cur.execute(sql)
    row = cur.fetchone()
    return int(row[0] or 0) if row else 0


def check_orphans(dsn: str, *, fix: bool = False) -> dict[str, Any]:
    import psycopg

    report: dict[str, Any] = {"dsn": _mask_dsn(dsn), "fix": fix}
    with psycopg.connect(_normalize_dsn(dsn)) as conn:
        with conn.cursor() as cur:
            report["knowledge_nodes_orphan_active"] = _scalar(
                cur,
                """
                SELECT count(*) FROM knowledge.knowledge_node n
                WHERE n.status = 'approved' AND n.is_deleted = false
                  AND NOT EXISTS (
                    SELECT 1 FROM public.projects p
                    WHERE p.id = n.project_id AND p.is_active = true
                  )
                """,
            )
            report["knowledge_nodes_orphan_total"] = _scalar(
                cur,
                """
                SELECT count(*) FROM knowledge.knowledge_node n
                WHERE NOT EXISTS (
                    SELECT 1 FROM public.projects p WHERE p.id = n.project_id
                )
                """,
            )
            report["knowledge_nodes_inactive_project"] = _scalar(
                cur,
                """
                SELECT count(*) FROM knowledge.knowledge_node n
                JOIN public.projects p ON p.id = n.project_id
                WHERE p.is_active = false AND n.status = 'approved'
                  AND n.is_deleted = false
                """,
            )
            report["approval_batches_orphan"] = _scalar(
                cur,
                """
                SELECT count(*) FROM knowledge.approval_batch b
                WHERE NOT EXISTS (
                  SELECT 1 FROM public.projects p WHERE p.id = b.project_id
                )
                """,
            )
            report["runtime_wikis_orphan"] = _scalar(
                cur,
                """
                SELECT count(*) FROM public.runtime_wikis w
                WHERE NOT EXISTS (
                  SELECT 1 FROM public.projects p
                  WHERE p.id = w.project_id AND p.is_active = true
                )
                """,
            )
            report["outbox_orphan"] = _scalar(
                cur,
                """
                SELECT count(*) FROM public.knowledge_outbox o
                WHERE o.status IN ('pending', 'processing')
                  AND NOT EXISTS (
                    SELECT 1 FROM public.projects p
                    WHERE p.id = o.project_id AND p.is_active = true
                  )
                """,
            )

            if fix:
                cur.execute(
                    """
                    UPDATE knowledge.knowledge_node n
                    SET status = 'archived', is_deleted = true, version = version + 1
                    WHERE n.status = 'approved' AND n.is_deleted = false
                      AND NOT EXISTS (
                        SELECT 1 FROM public.projects p
                        WHERE p.id = n.project_id AND p.is_active = true
                      )
                    RETURNING n.project_id
                    """
                )
                rows = cur.fetchall()
                archived = len(rows)
                project_ids = sorted({str(r[0]) for r in rows})
                report["fixed_archived_nodes"] = archived
                report["fixed_project_ids"] = project_ids
                if archived:
                    cur.execute(
                        """
                        INSERT INTO knowledge.audit_log
                          (actor, action, target_type, target_id, project_id, detail)
                        VALUES
                          ('system:orphan-check', 'archive_project_orphan',
                           'project', NULL, NULL, %s::jsonb)
                        """,
                        (
                            json.dumps(
                                {
                                    "archived_nodes": archived,
                                    "project_ids": project_ids[:200],
                                    "reason": "orphan_check_fix",
                                },
                                ensure_ascii=False,
                            ),
                        ),
                    )
                conn.commit()
            else:
                conn.rollback()
    return report


def _mask_dsn(dsn: str) -> str:
    try:
        from urllib.parse import urlparse

        parsed = urlparse(_normalize_dsn(dsn))
        host = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
        db = parsed.path or ""
        return f"{parsed.scheme}://***@{host}{port}{db}"
    except Exception:  # noqa: BLE001
        return "***"


def main() -> int:
    parser = argparse.ArgumentParser(description="检查/修复知识域孤儿数据")
    parser.add_argument("--dsn", default=_default_dsn(), help="PostgreSQL 连接串")
    parser.add_argument("--fix", action="store_true", help="软归档孤儿知识节点")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()
    report = check_orphans(args.dsn, fix=args.fix)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"孤儿检查完成 (dsn={report['dsn']}, fix={args.fix})")
        for key, value in report.items():
            if key not in {"dsn", "fix"}:
                print(f"  {key}: {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
