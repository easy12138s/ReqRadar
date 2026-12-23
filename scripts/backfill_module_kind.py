#!/usr/bin/env python3
"""历史 ModuleProfile 归类回填脚本（T1.1）。

把历史扫描/重建生成的 ModuleProfile 节点标记为 module_kind=code_directory，
避免与业务模块混淆。脚本可重复执行（仅处理缺少 module_kind 的匹配节点），
逐批提交并同步写入 revision（action=update，版本递增）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from reqradar.knowledge_svc.knowledge.models import KnowledgeNode  # noqa: E402
from reqradar.knowledge_svc.knowledge.revisions import record_revisions_bulk  # noqa: E402

BACKFILL_ACTOR = "system:backfill_module_kind"


async def backfill_module_kind(
    session_factory: Any,
    *,
    batch_size: int = 500,
    dry_run: bool = False,
) -> dict[str, Any]:
    """逐批归类历史扫描生成且缺少 module_kind 的 ModuleProfile。"""
    effective_batch = max(1, int(batch_size))
    processed = 0
    updated = 0
    batches = 0
    last_created_at = None
    last_id = None

    while True:
        clauses = [
            KnowledgeNode.type == "ModuleProfile",
            KnowledgeNode.properties["module_kind"].astext.is_(None),
            or_(
                KnowledgeNode.tags.contains(["module_profile", "rebuild"]),
                KnowledgeNode.source["source_ref"].astext == "profile:rebuild",
            ),
        ]
        if last_created_at is not None and last_id is not None:
            clauses.append(
                or_(
                    KnowledgeNode.created_at > last_created_at,
                    and_(
                        KnowledgeNode.created_at == last_created_at,
                        KnowledgeNode.id > last_id,
                    ),
                )
            )
        stmt = (
            select(KnowledgeNode)
            .where(*clauses)
            .order_by(KnowledgeNode.created_at.asc(), KnowledgeNode.id.asc())
            .limit(effective_batch)
        )
        async with session_factory() as session:
            rows = list((await session.execute(stmt)).scalars().all())
            if not rows:
                break
            batches += 1
            processed += len(rows)
            last_created_at = rows[-1].created_at
            last_id = rows[-1].id
            if dry_run:
                updated += len(rows)
                continue
            for node in rows:
                props = dict(node.properties or {})
                props["module_kind"] = "code_directory"
                node.properties = props
                source = dict(node.source or {})
                if not source.get("generated_by"):
                    source["generated_by"] = "profile_scan"
                    node.source = source
                node.version += 1
            await session.flush()
            await record_revisions_bulk(
                session, rows, action="update", actor=BACKFILL_ACTOR
            )
            await session.commit()
            updated += len(rows)

    return {
        "processed": processed,
        "updated": updated,
        "batches": batches,
        "batch_size": effective_batch,
        "dry_run": dry_run,
    }


def _normalize_dsn(dsn: str) -> str:
    value = dsn.strip()
    if value.startswith("postgresql://"):
        return "postgresql+psycopg_async://" + value[len("postgresql://") :]
    if value.startswith("postgresql+psycopg://"):
        return value.replace("postgresql+psycopg://", "postgresql+psycopg_async://", 1)
    if value.startswith("postgresql+asyncpg://"):
        return value.replace("postgresql+asyncpg://", "postgresql+psycopg_async://", 1)
    return value


async def _run(dsn: str, *, batch_size: int, dry_run: bool) -> dict[str, Any]:
    engine = create_async_engine(_normalize_dsn(dsn))
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        return await backfill_module_kind(factory, batch_size=batch_size, dry_run=dry_run)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    parser = argparse.ArgumentParser(description="回填历史扫描 ModuleProfile 的 module_kind")
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--dsn", default=None)
    args = parser.parse_args(argv)
    dsn = (
        args.dsn
        or os.environ.get("KNOWLEDGE_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or "postgresql+psycopg_async://reqradar:reqradar_dev@localhost:5432/reqradar"
    )
    stats = asyncio.run(_run(dsn, batch_size=args.batch_size, dry_run=args.dry_run))
    print(json.dumps(stats, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
