"""knowledge-service 内部 FastAPI 服务入口（端口 8006）。

- 仅容器网络访问，不对外暴露；
- 所有 `/internal/v2/knowledge/*` 接口强制校验服务级签名 + 短期 Principal token；
- 启动仅做扩展/图/profile/迁移版本校验（fail-fast），不执行任何 DDL/create_all。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from reqradar.knowledge_svc.config import Settings, get_settings
from reqradar.knowledge_svc.db.session import AsyncSessionLocal, engine
from reqradar.knowledge_svc.errors import KnowledgeError
from reqradar.knowledge_svc.health import run_health_checks
from reqradar.knowledge_svc.observability.logging import (
    bind_request_context,
    clear_request_context,
    configure_logging,
)
from services.knowledge.api import router as api_router

logger = logging.getLogger("reqradar.knowledge_service")


def _error_response(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    error: dict[str, Any] = {"code": code, "message": message}
    if details:
        error["details"] = details
    return JSONResponse(status_code=status_code, content={"error": error})


async def _stale_sweep_loop(
    session_factory: Callable[[], Any],
    settings: Settings,
    stop_event: asyncio.Event,
) -> None:
    """周期执行 freshness 标记任务（启动后先等待一个周期，失败记录告警不退出）。"""
    interval = max(1, int(settings.STALE_SWEEP_INTERVAL_SECONDS))
    from reqradar.knowledge_svc.application.governance import mark_stale_nodes

    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            break
        except TimeoutError:
            pass
        try:
            async with session_factory() as session:
                result = await mark_stale_nodes(session, stale_after_days=settings.STALE_AFTER_DAYS)
                await session.commit()
            if result.get("marked"):
                logger.info("freshness sweep marked %d nodes stale", result["marked"])
        except Exception as exc:  # noqa: BLE001 - 后台任务失败不退出循环
            logger.warning("freshness sweep failed: %s", exc)


async def _embed_reconcile_loop(
    session_factory: Callable[[], Any],
    settings: Settings,
    stop_event: asyncio.Event,
) -> None:
    """周期扫描缺失/旧签名向量的 approved 节点，自动创建补向量任务。"""
    interval = max(5, int(settings.EMBED_RECONCILE_INTERVAL_SECONDS))
    from reqradar.knowledge_svc.indexing.background_tasks import reconcile_missing_embeddings

    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            break
        except TimeoutError:
            pass
        try:
            count = await reconcile_missing_embeddings(session_factory=session_factory)
            if count:
                logger.info("embed reconcile queued %d nodes", count)
        except Exception as exc:  # noqa: BLE001 - 后台任务失败不退出循环
            logger.warning("embed reconcile failed: %s", exc)


def create_app(
    *,
    session_factory: Callable[[], Any] | None = None,
    settings: Settings | None = None,
    run_startup_checks: bool = True,
) -> FastAPI:
    cfg = settings or get_settings()
    sf = session_factory or AsyncSessionLocal

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        import os

        app.state.session_factory = sf
        app.state.settings = cfg
        configure_logging(
            level=getattr(logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO),
            fmt=cfg.OBS_LOG_FORMAT,
        )
        cfg.validate_runtime()
        health = await run_health_checks(sf, cfg)
        app.state.startup_health = health
        failed = [name for name, item in health["checks"].items() if not item.get("ok")]
        if run_startup_checks and health["status"] == "unhealthy":
            raise RuntimeError(f"knowledge-service 启动健康检查失败: {failed}")
        if health["status"] == "degraded":
            app.state.embedding_reindex_required = True
            logger.error(
                "knowledge-service 启动于 embedding 重建模式: %s；旧向量已按签名隔离，请执行 reindex",
                failed,
            )
        embedding_check = health["checks"].get("embedding") or {}
        if embedding_check.get("ok") and embedding_check.get("profile"):
            from reqradar.knowledge_svc.embedding.consistency import (
                resolve_profile_signature,
                set_active_embedding_signature,
                sync_embedding_state,
            )

            set_active_embedding_signature(resolve_profile_signature(cfg, embedding_check))
            try:
                state_result = await sync_embedding_state(sf, cfg, health_data=embedding_check)
                app.state.embedding_state_sync = state_result
            except Exception as exc:  # noqa: BLE001 - 状态记录失败不阻断启动
                logger.warning("embedding_state 记录失败: %s", exc)
        logger.info("knowledge-service 启动 (health=%s)", health["status"])
        stale_stop = asyncio.Event()
        stale_task: asyncio.Task[Any] | None = None
        if cfg.STALE_SWEEP_ENABLED:
            stale_task = asyncio.create_task(_stale_sweep_loop(sf, cfg, stale_stop))
        embed_reconcile_stop = asyncio.Event()
        embed_reconcile_task: asyncio.Task[Any] | None = None
        embedding_available = bool(embedding_check.get("ok") and embedding_check.get("profile"))
        if cfg.EMBED_RECONCILE_ENABLED and embedding_available:
            embed_reconcile_task = asyncio.create_task(
                _embed_reconcile_loop(sf, cfg, embed_reconcile_stop)
            )
        # 启动恢复：残留 pending/running 补向量任务重新认领；入队失败/缺失向量的节点自动补建任务
        if embedding_available:
            try:
                from reqradar.knowledge_svc.indexing.background_tasks import (
                    reconcile_orphan_tasks,
                )

                await reconcile_orphan_tasks(session_factory=sf)
            except Exception as exc:  # noqa: BLE001 - 恢复失败记录告警不阻断启动
                logger.warning("reconcile_orphan_tasks 失败: %s", exc)
            try:
                from reqradar.knowledge_svc.indexing.background_tasks import (
                    reconcile_missing_embeddings,
                )

                await reconcile_missing_embeddings(session_factory=sf)
            except Exception as exc:  # noqa: BLE001 - 恢复失败记录告警不阻断启动
                logger.warning("reconcile_missing_embeddings 失败: %s", exc)
        try:
            yield
        finally:
            stale_stop.set()
            if stale_task is not None:
                stale_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await stale_task
            embed_reconcile_stop.set()
            if embed_reconcile_task is not None:
                embed_reconcile_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await embed_reconcile_task
        # 关闭注入 session_factory 对应的 engine（测试/自定义注入场景避免误关模块级 engine）
        bind = getattr(getattr(sf, "kw", {}), "get", lambda *_: None)("bind")
        if bind is not None and hasattr(bind, "dispose"):
            with suppress(Exception):
                await bind.dispose()
        elif sf is AsyncSessionLocal:
            await engine.dispose()
        with suppress(Exception):
            from reqradar.knowledge_svc.embedding.client import (
                get_embedding_client,
            )

            await get_embedding_client().close()
            get_embedding_client.cache_clear()
        logger.info("knowledge-service 关闭")

    app = FastAPI(
        title="ReqRadar Knowledge Service",
        version="2.0.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = cfg
    app.state.session_factory = sf

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex
        trace_id = request.headers.get("X-Trace-Id") or request_id
        request.state.request_id = request_id
        request.state.trace_id = trace_id
        bind_request_context(
            request_id=request_id,
            trace_id=trace_id,
            method=request.method,
            path=request.url.path,
        )
        try:
            response = await call_next(request)
        finally:
            clear_request_context()
        response.headers["X-Request-Id"] = request_id
        response.headers["X-Trace-Id"] = trace_id
        return response

    @app.exception_handler(KnowledgeError)
    async def handle_knowledge_error(request: Request, exc: KnowledgeError):
        if exc.http_status >= 500:
            logger.exception("knowledge error: %s", exc)
        return _error_response(exc.http_status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        return _error_response(
            422, "VALIDATION_ERROR", "请求参数校验失败", {"errors": exc.errors()}
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException):
        code = "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR"
        return _error_response(exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception):
        request_id = getattr(request.state, "request_id", None)
        logger.exception("unhandled error (request_id=%s): %s", request_id, exc)
        return _error_response(500, "INTERNAL_ERROR", "内部服务错误")

    @app.get("/health")
    async def health(request: Request):
        result = await run_health_checks(
            request.app.state.session_factory, request.app.state.settings
        )
        status_code = 200 if result["status"] == "ok" else 503
        return JSONResponse(status_code=status_code, content=result)

    @app.get("/metrics")
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    app.include_router(api_router, prefix="/internal/v2/knowledge")
    return app


app = create_app()
