"""knowledge-service 健康检查（fail-fast）：扩展/FTS/AGE 图/迁移版本/触发器/Embedding profile。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from alembic.script import ScriptDirectory
from sqlalchemy import text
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
    result = await session.execute(
        text("SELECT 1 FROM pg_ts_config WHERE cfgname = 'chinese'")
    )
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
    """校验 embedding_state 表可用，并报告与当前 profile 签名的基线一致性。"""
    from reqradar.knowledge_svc.embedding.consistency import compute_profile_signature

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

    current = None
    if embedding_check.get("ok"):
        current = compute_profile_signature(
            settings.EMBEDDING_PROFILE,
            embedding_check,
            settings.EMBEDDING_PROFILE_VERSION
            or str(embedding_check.get("version") or ""),
        )
    latest_signature = row[0] if row else None
    if current is None or latest_signature is None:
        changed = False
    else:
        changed = latest_signature != current
    return {
        "ok": True,
        "latest_signature": latest_signature,
        "current_signature": current,
        "changed": changed,
    }


async def check_migration_version(session: AsyncSession) -> dict[str, Any]:
    expected = expected_knowledge_head()
    try:
        result = await session.execute(
            text("SELECT version_num FROM knowledge.alembic_version")
        )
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
            expected_version
            and reported_version
            and str(reported_version) != str(expected_version)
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
                    checks["age_labels"] = await check_age_labels(
                        session, cfg.AGE_GRAPH_NAME
                    )
                else:
                    checks["age_labels"] = {"ok": False, "skipped": True}
                checks["migration"] = await check_migration_version(session)
                checks["fts_trigger"] = await check_fts_trigger(session)
            else:
                for key in (
                    "extensions",
                    "fts_config",
                    "age_graph",
                    "age_labels",
                    "migration",
                    "fts_trigger",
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
                checks["embedding_state"] = await check_embedding_state(
                    session, cfg, embedding
                )
        except Exception as exc:  # noqa: BLE001
            checks["embedding_state"] = {"ok": False, "error": type(exc).__name__}
    else:
        checks["embedding_state"] = {"ok": False, "skipped": True}

    status = "ok" if all(item.get("ok") for item in checks.values()) else "unhealthy"
    return {
        "status": status,
        "service": "knowledge-service",
        "version": "2.0.0",
        "checks": checks,
    }
