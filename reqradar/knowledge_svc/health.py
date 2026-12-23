"""knowledge-service 健康检查（fail-fast）：扩展/FTS/AGE 图/迁移版本/触发器/Embedding profile。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from alembic.script import ScriptDirectory
from sqlalchemy import func, text
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.config import Settings, get_settings
from reqradar.knowledge_svc.knowledge.fts import TRIGGER_FUNCTION, TRIGGER_NAME
from reqradar.knowledge_svc.knowledge.registry import NODE_TYPE_DEFS

REQUIRED_EXTENSIONS = ("age", "vector", "zhparser")


def _knowledge_alembic_dir() -> Path:
    root = Path(__file__).resolve().parents[2]
    return root / "services" / "knowledge" / "alembic"


def expected_knowledge_head() -> str | None:
    """读取 knowledge 迁移域 head revision。"""
    try:
        script = ScriptDirectory(str(_knowledge_alembic_dir()))
        return script.get_current_head()
    except Exception:  # noqa: BLE001
        return None


async def check_database(session: AsyncSession) -> dict[str, Any]:
    try:
        await session.execute(text("SELECT 1"))
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__}


async def check_extensions(session: AsyncSession) -> dict[str, Any]:
    result = await session.execute(
        text("SELECT extname FROM pg_extension WHERE extname = ANY(:names)"),
        {"names": list(REQUIRED_EXTENSIONS)},
    )
    installed = {row[0] for row in result}
    missing = [name for name in REQUIRED_EXTENSIONS if name not in installed]
    return {"ok": not missing, "missing": missing}


async def check_chinese_fts(session: AsyncSession) -> dict[str, Any]:
    result = await session.execute(text("SELECT 1 FROM pg_ts_config WHERE cfgname = 'chinese'"))
    return {"ok": result.first() is not None, "config": "public.chinese"}


async def check_age_graph(session: AsyncSession, graph_name: str) -> dict[str, Any]:
    try:
        result = await session.execute(
            text("SELECT 1 FROM ag_catalog.ag_graph WHERE name = :name"),
            {"name": graph_name},
        )
        return {"ok": result.first() is not None, "graph": graph_name}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "graph": graph_name, "error": type(exc).__name__}


async def check_age_labels(session: AsyncSession, graph_name: str) -> dict[str, Any]:
    """校验注册表全部节点/边类型均已在 AGE graph 中注册为 label。"""
    from reqradar.knowledge_svc.knowledge.registry import EDGE_TYPES, NODE_TYPES

    result = await session.execute(
        text(
            "SELECT l.name FROM ag_catalog.ag_label l "
            "JOIN ag_catalog.ag_graph g ON g.graphid = l.graph "
            "WHERE g.name = :graph"
        ),
        {"graph": graph_name},
    )
    existing = {row[0] for row in result}
    missing_nodes = sorted(set(NODE_TYPES) - existing)
    missing_edges = sorted(set(EDGE_TYPES) - existing)
    return {
        "ok": not missing_nodes and not missing_edges,
        "missing_node_labels": missing_nodes,
        "missing_edge_labels": missing_edges,
    }


async def check_embedding_state(
    session: AsyncSession, settings: Settings, embedding_check: dict[str, Any]
) -> dict[str, Any]:
    """校验 embedding_state 基线与当前签名一致性，并统计待重嵌的旧向量。"""
    from sqlalchemy import or_, select

    from reqradar.knowledge_svc.embedding.consistency import resolve_profile_signature
    from reqradar.knowledge_svc.knowledge.models import KnowledgeNode, NodeEmbedding

    try:
        result = await session.execute(
            text(
                "SELECT signature, profile_id, model, dimension, version, detected_at "
                "FROM knowledge.embedding_state ORDER BY detected_at DESC LIMIT 1"
            )
        )
        row = result.first()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__}

    # embedding 不可用或 profile 不匹配时由 embedding 检查项本身报错；此处不重复判定签名变化
    if (
        not embedding_check.get("ok")
        or embedding_check.get("profile") != settings.EMBEDDING_PROFILE
    ):
        return {
            "ok": True,
            "skipped": True,
            "reason": "embedding_unavailable_or_profile_mismatch",
            "latest_signature": row[0] if row else None,
            "current_signature": None,
            "changed": False,
            "stale_embedding_count": 0,
            "reindex_required": False,
        }

    current = resolve_profile_signature(settings, embedding_check)
    latest_signature = row[0] if row else None
    changed = latest_signature is not None and latest_signature != current
    stale_conditions = [
        NodeEmbedding.profile_id != settings.EMBEDDING_PROFILE,
        NodeEmbedding.model_signature.isnot(None) & (NodeEmbedding.model_signature != current),
    ]
    if changed:
        # 基线变化时，历史 NULL 签名同样视为旧向量（不得参与检索/计入就绪）
        stale_conditions.append(NodeEmbedding.model_signature.is_(None))
    stale_count = int(
        (
            await session.execute(
                select(func.count())
                .select_from(NodeEmbedding)
                .join(KnowledgeNode, KnowledgeNode.id == NodeEmbedding.node_id)
                .where(
                    KnowledgeNode.status == "approved",
                    KnowledgeNode.is_deleted.is_(False),
                    or_(*stale_conditions),
                )
            )
        ).scalar_one()
    )
    reindex_required = changed or stale_count > 0
    return {
        "ok": not reindex_required,
        "latest_signature": latest_signature,
        "current_signature": current,
        "changed": changed,
        "stale_embedding_count": stale_count,
        "reindex_required": reindex_required,
    }


async def check_vector_column_dimension(
    session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    """校验 knowledge.node_embedding.content_vector 列维度与配置一致。"""
    try:
        result = await session.execute(
            text(
                "SELECT format_type(a.atttypid, a.atttypmod) "
                "FROM pg_attribute a "
                "JOIN pg_class c ON c.oid = a.attrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'knowledge' AND c.relname = 'node_embedding' "
                "AND a.attname = 'content_vector' AND NOT a.attisdropped"
            )
        )
        column_type = result.scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__}
    expected = int(settings.EMBEDDING_DIMENSION)
    actual: int | None = None
    if (
        isinstance(column_type, str)
        and column_type.startswith("vector(")
        and column_type.endswith(")")
    ):
        try:
            actual = int(column_type[len("vector(") : -1])
        except ValueError:
            actual = None
    return {
        "ok": actual == expected,
        "column_type": column_type,
        "actual_dimension": actual,
        "expected_dimension": expected,
    }


async def check_migration_version(session: AsyncSession) -> dict[str, Any]:
    expected = expected_knowledge_head()
    try:
        result = await session.execute(text("SELECT version_num FROM knowledge.alembic_version"))
        current = [row[0] for row in result]
    except Exception:  # noqa: BLE001
        return {"ok": False, "current": [], "expected": expected}
    ok = bool(expected) and expected in current
    return {"ok": ok, "current": current, "expected": expected}


async def check_fts_trigger(session: AsyncSession) -> dict[str, Any]:
    """校验触发器存在且覆盖注册表中全部带 fts_fields 的节点类型。"""
    result = await session.execute(
        text(
            "SELECT 1 FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE t.tgname = :tgname AND c.relname = 'knowledge_node' "
            "AND n.nspname = 'knowledge'"
        ),
        {"tgname": TRIGGER_NAME},
    )
    if result.first() is None:
        return {"ok": False, "trigger": False, "missing_types": []}

    try:
        fn = await session.execute(
            text("SELECT pg_get_functiondef(to_regprocedure(:qualified))"),
            {"qualified": f"knowledge.{TRIGGER_FUNCTION}()"},
        )
        definition = str(fn.scalar_one())
    except Exception:  # noqa: BLE001
        return {"ok": False, "trigger": True, "missing_types": [], "function": False}

    missing = [
        name
        for name, defn in NODE_TYPE_DEFS.items()
        if defn.fts_fields and f"WHEN '{name}'" not in definition
    ]
    return {"ok": not missing, "trigger": True, "missing_types": missing}


async def check_embedding(settings: Settings) -> dict[str, Any]:
    url = f"http://{settings.EMBEDDING_HOST}:{settings.EMBEDDING_PORT}/health"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url)
        if resp.status_code != 200:
            return {"ok": False, "error": f"HTTP {resp.status_code}", "url": url}
        data = resp.json()
        profile_ok = data.get("profile") == settings.EMBEDDING_PROFILE
        dimension_ok = int(data.get("dimension", -1)) == settings.EMBEDDING_DIMENSION
        expected_version = settings.EMBEDDING_PROFILE_VERSION
        reported_version = data.get("version")
        version_ok = not (
            expected_version and reported_version and str(reported_version) != str(expected_version)
        )
        return {
            "ok": profile_ok and dimension_ok and version_ok,
            "provider": data.get("provider"),
            "profile": data.get("profile"),
            "version": data.get("version"),
            "expected_profile": settings.EMBEDDING_PROFILE,
            "expected_version": settings.EMBEDDING_PROFILE_VERSION or None,
            "model": data.get("model"),
            "dimension": data.get("dimension"),
            "expected_dimension": settings.EMBEDDING_DIMENSION,
            "has_rerank": data.get("has_rerank"),
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__, "url": url}


async def run_health_checks(
    session_factory: Callable[[], Any],
    settings: Settings | None = None,
) -> dict[str, Any]:
    """执行全部健康检查；返回 checks 与整体 status。"""
    cfg = settings or get_settings()
    checks: dict[str, Any] = {}
    try:
        async with session_factory() as session:
            db = await check_database(session)
            checks["database"] = db
            if db["ok"]:
                checks["extensions"] = await check_extensions(session)
                checks["fts_config"] = await check_chinese_fts(session)
                checks["age_graph"] = await check_age_graph(session, cfg.AGE_GRAPH_NAME)
                if checks["age_graph"].get("ok"):
                    checks["age_labels"] = await check_age_labels(session, cfg.AGE_GRAPH_NAME)
                else:
                    checks["age_labels"] = {"ok": False, "skipped": True}
                checks["migration"] = await check_migration_version(session)
                checks["fts_trigger"] = await check_fts_trigger(session)
                checks["vector_schema"] = await check_vector_column_dimension(session, cfg)
            else:
                for key in (
                    "extensions",
                    "fts_config",
                    "age_graph",
                    "age_labels",
                    "migration",
                    "fts_trigger",
                    "vector_schema",
                ):
                    checks[key] = {"ok": False, "skipped": True}
    except Exception as exc:  # noqa: BLE001
        checks["database"] = {"ok": False, "error": type(exc).__name__}
        for key in (
            "extensions",
            "fts_config",
            "age_graph",
            "age_labels",
            "migration",
            "fts_trigger",
            "vector_schema",
        ):
            checks.setdefault(key, {"ok": False, "skipped": True})

    embedding = await check_embedding(cfg)
    if not cfg.HEALTH_REQUIRE_EMBEDDING and not embedding.get("ok"):
        embedding["required"] = False
        embedding["ok"] = True
    else:
        embedding["required"] = cfg.HEALTH_REQUIRE_EMBEDDING
    checks["embedding"] = embedding

    if checks.get("database", {}).get("ok"):
        try:
            async with session_factory() as session:
                checks["embedding_state"] = await check_embedding_state(session, cfg, embedding)
        except Exception as exc:  # noqa: BLE001
            checks["embedding_state"] = {"ok": False, "error": type(exc).__name__}
    else:
        checks["embedding_state"] = {"ok": False, "skipped": True}

    failed = [name for name, item in checks.items() if not item.get("ok")]
    if not failed:
        status = "ok"
    elif failed == ["embedding_state"] and checks["embedding_state"].get("reindex_required"):
        # 模型/签名变更时允许启动进入重建模式（旧向量已隔离，不参与检索），
        # 但健康状态保持 degraded 直到显式 reindex 完成。
        status = "degraded"
    else:
        status = "unhealthy"
    return {
        "status": status,
        "service": "knowledge-service",
        "version": "2.0.0",
        "checks": checks,
    }
