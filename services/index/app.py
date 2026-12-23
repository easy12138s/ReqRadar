"""Index Service — 向量检索 + Checkpoint 存储 + L3 知识管理。

对齐 I-01 §3 契约，实现 Checkpoint / 向量检索 / L3 知识的完整端点。
"""

from __future__ import annotations

import json
import logging
import os
import time
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import create_engine as sync_create_engine
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from reqradar.kernel.database import create_engine, create_session_factory
from reqradar.kernel.observability import (
    configure_service_logging,
    observe_request,
)

logger = logging.getLogger(__name__)

_start_time: float = 0.0


# ── Pydantic 请求/响应模型 ──────────────────────────────────────────────


class ErrorDetail(BaseModel):
    """错误详情 (I-01 §2.2)。"""

    code: str = Field(description="错误码")
    message: str = Field(description="错误信息")
    details: dict = Field(default_factory=dict, description="错误详情")


class ErrorResponse(BaseModel):
    """统一错误响应 (I-01 §2.2)。"""

    error: ErrorDetail = Field(description="错误详情")


# ── Checkpoint 模型 (§3.1-3.4) ──────────────────────────────────────────


class CheckpointCreateRequest(BaseModel):
    """创建 Checkpoint 请求体 (§3.1)。"""

    session_id: str = Field(description="会话 ID")
    version: int = Field(description="版本号，同一 Session 内严格递增")
    previous_version: int | None = Field(default=None, description="前一版本号")
    type: str = Field(description="检查点类型: STEP_COMPLETE/TOOL_PRE/TOOL_POST/MANUAL/PERIODIC")
    state_summary: dict = Field(description="状态摘要，用于列表查询")
    diff: dict | None = Field(default=None, description="与前一版本的差异")
    hot_state: dict = Field(description="热状态数据，≤ 1MB")
    cold_state_json: str | None = Field(default=None, description="冷状态完整 JSON")
    metadata: dict | None = Field(default=None, description="元数据")


class CheckpointCreateResponse(BaseModel):
    """创建 Checkpoint 响应体 (§3.1)。"""

    checkpoint_id: str = Field(description="检查点 ID")
    version: int = Field(description="版本号")
    full_state_uri: str = Field(description="完整状态存储 URI")
    created_at: str = Field(description="创建时间 (ISO 8601 UTC)")


class CheckpointListItem(BaseModel):
    """Checkpoint 列表条目 (§3.3)。"""

    checkpoint_id: str = Field(description="检查点 ID")
    version: int = Field(description="版本号")
    type: str = Field(description="检查点类型")
    state_summary: dict = Field(description="状态摘要")


class CheckpointListResponse(BaseModel):
    """Checkpoint 列表响应 (§3.3)。"""

    session_id: str = Field(description="会话 ID")
    total: int = Field(description="总数")
    items: list[CheckpointListItem] = Field(description="检查点列表")
    has_more: bool = Field(description="是否有更多数据")


class CheckpointDiffVersionItem(BaseModel):
    """版本差异条目 (§3.4)。"""

    version: int = Field(description="版本号")
    type: str = Field(description="检查点类型")
    diff: dict | None = Field(default=None, description="版本差异")


class CheckpointDiffResponse(BaseModel):
    """版本差异响应 (§3.4)。"""

    from_version: int = Field(description="起始版本")
    to_version: int = Field(description="目标版本")
    diffs: list[CheckpointDiffVersionItem] = Field(description="差异列表")


# ── 向量检索模型 (§3.5) ─────────────────────────────────────────────────


class VectorSearchRequest(BaseModel):
    """向量检索请求体 (§3.5)。"""

    project_id: str = Field(description="项目 ID")
    collection: str = Field(description="集合名称: requirements / code")
    query_text: str = Field(description="查询文本")
    top_k: int = Field(default=10, description="返回数量上限")
    filters: dict | None = Field(default=None, description="ChromaDB where 条件")
    min_score: float | None = Field(default=None, description="最低相似度阈值")


class VectorSearchResultItem(BaseModel):
    """向量检索结果条目。"""

    id: str = Field(description="chunk ID")
    content: str = Field(description="内容")
    metadata: dict = Field(description="元数据")
    score: float = Field(description="相似度分数")


class VectorSearchResponse(BaseModel):
    """向量检索响应 (§3.5)。"""

    results: list[VectorSearchResultItem] = Field(description="检索结果")
    query_time_ms: int = Field(description="查询耗时 (毫秒)")


# ── 辅助函数 ────────────────────────────────────────────────────────────

# 合法的检查点类型集合
_VALID_CHECKPOINT_TYPES = frozenset(
    {"STEP_COMPLETE", "TOOL_PRE", "TOOL_POST", "MANUAL", "PERIODIC"}
)


def _iso(dt: datetime | None) -> str | None:
    """将 datetime 转换为 ISO 8601 UTC 字符串。"""
    if dt is None:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _http_error(
    status_code: int, code: str, message: str, details: dict | None = None
) -> HTTPException:
    """构造统一格式的 HTTP 错误（对齐 I-01 §2.2）。"""
    return HTTPException(
        status_code=status_code,
        detail={"error": {"code": code, "message": message, "details": details or {}}},
    )


def _validate_checkpoint_type(value: str) -> None:
    """校验检查点类型是否合法。"""
    if value not in _VALID_CHECKPOINT_TYPES:
        raise _http_error(
            400,
            "INVALID_CHECKPOINT_TYPE",
            f"不支持的检查点类型: {value}",
            {"valid": sorted(_VALID_CHECKPOINT_TYPES)},
        )


# ── Checkpoint PG 持久化辅助函数 ────────────────────────────────────────


def _checkpoint_orm_to_dict(cp) -> dict:
    """将 Checkpoint ORM 对象转换为内存缓存字典格式。

    参数:
        cp: Checkpoint ORM 实例
    返回:
        与 create_checkpoint 中内存字典结构一致的 dict
    """
    return {
        "checkpoint_id": str(cp.checkpoint_id),
        "session_id": str(cp.session_id),
        "version": cp.version,
        "previous_version": cp.previous_version,
        "type": cp.type,
        "state_summary": cp.state_summary or {},
        "diff": cp.diff,
        "hot_state": cp.hot_state or {},
        # PG 不存储 cold_state_json，冷状态通过 full_state_uri 访问
        "cold_state_json": None,
        "metadata": cp.metadata_ or {},
        "created_at": cp.created_at,
    }


def _load_all_checkpoints_from_pg(app_state) -> None:
    """启动时从 PG 全量加载 checkpoints 到内存缓存。

    按 session_id 分组回填 app_state.checkpoints。
    失败时仅记录日志，不阻断启动（内存缓存保持空字典，读路径会回查 PG）。
    """
    from reqradar.kernel.models import Checkpoint as CheckpointModel

    session = None
    try:
        session = app_state.sync_db_session_factory()
        # 按 version 升序加载，保证内存列表与版本链顺序一致
        stmt = select(CheckpointModel).order_by(CheckpointModel.version.asc())
        results = session.execute(stmt).scalars().all()
        cache: dict[str, list[dict]] = {}
        for cp in results:
            sid = str(cp.session_id)
            cache.setdefault(sid, []).append(_checkpoint_orm_to_dict(cp))
        app_state.checkpoints = cache
        logger.info(
            "启动加载 checkpoints 完成: %d 个 session, %d 条记录",
            len(cache),
            len(results),
        )
    except Exception as e:
        # 加载失败不阻断启动，读路径会按需回查 PG
        logger.warning("启动加载 checkpoints 失败，内存缓存为空: %s", e)
    finally:
        if session:
            session.close()


def _load_session_checkpoints_from_pg(session_id: str, app_state) -> bool:
    """从 PG 加载指定 session 的 checkpoints 到内存缓存（读路径 miss 回查）。

    参数:
        session_id: 会话 ID 字符串
        app_state: FastAPI app.state
    返回:
        True 表示 PG 查询成功（无论是否有数据），False 表示 PG 不可用
    """
    from uuid import UUID

    from reqradar.kernel.models import Checkpoint as CheckpointModel

    session = None
    try:
        session = app_state.sync_db_session_factory()
        stmt = (
            select(CheckpointModel)
            .where(CheckpointModel.session_id == UUID(session_id))
            .order_by(CheckpointModel.version.asc())
        )
        results = session.execute(stmt).scalars().all()
        # 即使为空也写入缓存，避免重复查询 PG（空列表表示该 session 无 checkpoint）
        app_state.checkpoints[session_id] = [_checkpoint_orm_to_dict(cp) for cp in results]
        return True
    except Exception as e:
        logger.warning("从 PG 加载 session %s checkpoints 失败: %s", session_id, e)
        return False
    finally:
        if session:
            session.close()


def _get_pg_max_version(session_id: str, app_state) -> int:
    """查询 PG 中指定 session 的最大版本号。

    用于版本冲突防护：重启后内存可能为空，必须回查 PG 防止
    与已持久化的版本冲突。

    参数:
        session_id: 会话 ID 字符串
        app_state: FastAPI app.state
    返回:
        最大版本号；无记录或查询失败时返回 0
    """
    from uuid import UUID

    from reqradar.kernel.models import Checkpoint as CheckpointModel

    session = None
    try:
        session = app_state.sync_db_session_factory()
        stmt = select(func.max(CheckpointModel.version)).where(
            CheckpointModel.session_id == UUID(session_id)
        )
        result = session.execute(stmt).scalar()
        return int(result) if result is not None else 0
    except Exception as e:
        logger.warning("查询 session %s 的 max(version) 失败: %s", session_id, e)
        return 0
    finally:
        if session:
            session.close()


# ── 应用生命周期 ────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    """初始化/清理服务资源。"""
    global _start_time
    _start_time = time.time()
    configure_service_logging("index-service")
    logger.info("Index Service 启动 (port 8003)")
    app.state.checkpoints = {}  # session_id -> list[dict]

    # 初始化数据库引擎和会话工厂
    database_url = os.environ.get("DATABASE_URL", "sqlite+aiosqlite:///./reqradar_dev.db")
    engine = create_engine(database_url)
    db_session_factory = create_session_factory(engine)
    app.state.db_session_factory = db_session_factory

    # 初始化同步 DB 会话工厂（代码依赖图/旧同步操作使用）
    sync_db_url = database_url.replace("+asyncpg", "").replace("+aiosqlite", "")
    app.state.sync_db_session_factory = sessionmaker(sync_create_engine(sync_db_url))

    # 从 PG 全量加载 checkpoints 到内存缓存，避免重启后丢失历史版本
    _load_all_checkpoints_from_pg(app.state)

    # 初始化 PgVectorStore（替代 ChromaDB）
    try:
        from reqradar.index_svc.vector_store import PgVectorStore

        app.state.vector_store = PgVectorStore(
            db_session_factory=db_session_factory,
            collection_name="requirements",
        )
        logger.info("PgVectorStore 已初始化")
    except Exception as e:
        logger.warning("PgVectorStore 初始化失败，检索降级为空: %s", e)
        app.state.vector_store = None

    yield
    await engine.dispose()
    logger.info("Index Service 关闭")


app = FastAPI(
    title="ReqRadar Index Service",
    version="2.0.0",
    lifespan=lifespan,
)


async def get_db(request: Request) -> AsyncSession:
    """获取数据库会话。"""
    factory = request.app.state.db_session_factory
    async with factory() as session:
        yield session


@app.exception_handler(HTTPException)
async def _http_exception_handler(_request: Request, exc: HTTPException):
    """统一错误响应格式，对齐 I-01 §2.2。"""
    return JSONResponse(status_code=exc.status_code, content=exc.detail)


INTERNAL_API_KEY = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")


@app.middleware("http")
async def verify_internal_api_key(request: Request, call_next):
    """校验入站请求的 X-Internal-API-Key 头。"""
    if request.url.path in ("/health", "/metrics", "/docs", "/openapi.json", "/redoc"):
        return await call_next(request)
    api_key = request.headers.get("X-Internal-API-Key", "")
    if api_key != INTERNAL_API_KEY:
        return JSONResponse(
            status_code=401,
            content={"error": {"code": "UNAUTHORIZED", "message": "Invalid Internal API Key"}},
        )
    return await call_next(request)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    return await observe_request(request, call_next, service="index-service")


# ── 健康检查 ────────────────────────────────────────────────────────────


@app.get("/health")
async def health():
    """服务健康检查。"""
    return {"status": "ok", "service": "index", "uptime_seconds": int(time.time() - _start_time)}


@app.get("/metrics")
async def metrics():
    """Prometheus 指标（向量检索/embedding 调用等；内网可达）。"""
    try:
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
        from starlette.responses import Response

        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
    except Exception:  # noqa: BLE001
        from starlette.responses import PlainTextResponse

        return PlainTextResponse("", media_type="text/plain")


# ── Checkpoint 端点 (§3.1-3.4) ──────────────────────────────────────────


@app.post("/internal/v2/checkpoints", status_code=201, response_model=CheckpointCreateResponse)
async def create_checkpoint(req: CheckpointCreateRequest, request: Request):
    """创建 Checkpoint (§3.1)。"""
    store: dict[str, list[dict]] = request.app.state.checkpoints
    session_cps = store.setdefault(req.session_id, [])

    _validate_checkpoint_type(req.type)

    # 版本冲突防护：综合内存与 PG 的最大版本号判断
    # 重启后内存可能为空，必须回查 PG 防止与已持久化的版本冲突
    memory_max = session_cps[-1]["version"] if session_cps else 0
    pg_max = _get_pg_max_version(req.session_id, request.app.state)
    latest_version = max(memory_max, pg_max)

    if req.version <= latest_version:
        raise _http_error(
            409,
            "VERSION_CONFLICT",
            f"版本冲突: 新版本 {req.version} ≤ 最新版本 {latest_version}",
            {"expected_gt": latest_version, "actual": req.version},
        )
    if req.previous_version is not None and req.previous_version != latest_version:
        raise _http_error(
            409,
            "VERSION_CONFLICT",
            f"版本链断裂: previous_version={req.previous_version} ≠ 最新版本 {latest_version}",
            {"expected": latest_version, "actual": req.previous_version},
        )

    checkpoint_id = str(uuid4())
    now = datetime.now(UTC)

    checkpoint = {
        "checkpoint_id": checkpoint_id,
        "session_id": req.session_id,
        "version": req.version,
        "previous_version": req.previous_version,
        "type": req.type,
        "state_summary": req.state_summary,
        "diff": req.diff,
        "hot_state": req.hot_state,
        "cold_state_json": req.cold_state_json,
        "metadata": req.metadata or {},
        "created_at": now,
    }
    # 先写入内存缓存，PG 持久化失败时会回滚
    session_cps.append(checkpoint)
    session_cps.sort(key=lambda c: c["version"])

    # PG 持久化：失败时回滚内存写入并抛 503，让上游重试
    from uuid import UUID

    from reqradar.kernel.models import Checkpoint as CheckpointModel

    session = None
    try:
        session = request.app.state.sync_db_session_factory()
        db_cp = CheckpointModel(
            checkpoint_id=UUID(checkpoint_id),
            session_id=UUID(req.session_id),
            version=req.version,
            previous_version=req.previous_version,
            created_by="cognitive-rt",
            type=req.type,
            state_summary=req.state_summary,
            diff=req.diff or {},
            hot_state=req.hot_state,
            full_state_uri=f"minio://checkpoints/{req.session_id}/v{req.version}/context_snapshot.json",
            metadata_=req.metadata or {},
        )
        session.add(db_cp)
        session.commit()
    except Exception as e:
        # PG 写失败：回滚 DB 事务、移除内存中的脏数据，抛 503 让上游重试
        logger.error("Checkpoint PG 持久化失败: %s", e)
        with suppress(ValueError):
            session_cps.remove(checkpoint)
        if session:
            with suppress(Exception):
                session.rollback()
        raise _http_error(
            503,
            "CHECKPOINT_PERSISTENCE_FAILED",
            "Checkpoint 持久化失败，请重试",
            {"session_id": req.session_id, "version": req.version},
        ) from e
    finally:
        if session:
            session.close()

    logger.info(
        "Checkpoint 创建: session=%s version=%d type=%s", req.session_id, req.version, req.type
    )

    return CheckpointCreateResponse(
        checkpoint_id=checkpoint_id,
        version=req.version,
        full_state_uri=f"minio://checkpoints/{req.session_id}/v{req.version}/context_snapshot.json",
        created_at=_iso(now),
    )


@app.get("/internal/v2/checkpoints/{session_id}")
async def get_checkpoint(
    session_id: str,
    request: Request,
    v: int | None = Query(default=None, description="版本号，null 表示最新"),
    include_cold: bool = Query(default=False, description="是否返回冷状态数据"),
    at: str | None = Query(default=None, description="获取特定时间点的最新版本 (ISO 8601 UTC)"),
):
    """查询 Checkpoint (§3.2)。"""
    store: dict[str, list[dict]] = request.app.state.checkpoints
    # 内存未命中时回查 PG，避免重启后读不到历史 checkpoint
    if session_id not in store:
        if not _load_session_checkpoints_from_pg(session_id, request.app.state):
            raise _http_error(
                503,
                "CHECKPOINT_STORE_UNAVAILABLE",
                "持久化存储不可用，无法查询 checkpoint",
                {"session_id": session_id},
            )
    session_cps = store.get(session_id, [])

    if not session_cps:
        raise _http_error(404, "CHECKPOINT_NOT_FOUND", f"Session {session_id} 无 Checkpoint")

    target: dict | None = None

    if v is not None:
        for cp in session_cps:
            if cp["version"] == v:
                target = cp
                break
        if target is None:
            raise _http_error(
                404, "CHECKPOINT_NOT_FOUND", f"Session {session_id} 无版本 {v} 的 Checkpoint"
            )
    elif at is not None:
        try:
            at_dt = datetime.fromisoformat(at)
        except ValueError as err:
            raise _http_error(400, "INVALID_DATETIME", f"无效的时间格式: {at}") from err
        for cp in reversed(session_cps):
            if cp["created_at"] <= at_dt:
                target = cp
                break
        if target is None:
            raise _http_error(
                404, "CHECKPOINT_NOT_FOUND", f"Session {session_id} 在 {at} 之前无 Checkpoint"
            )
    else:
        target = session_cps[-1]

    cold_state = None
    if include_cold and target.get("cold_state_json"):
        try:
            cold_state = json.loads(target["cold_state_json"])
        except (json.JSONDecodeError, TypeError):
            cold_state = target["cold_state_json"]

    return {
        "checkpoint_id": target["checkpoint_id"],
        "session_id": target["session_id"],
        "version": target["version"],
        "previous_version": target.get("previous_version"),
        "created_at": _iso(target["created_at"]),
        "type": target["type"],
        "state_summary": target["state_summary"],
        "diff": target.get("diff"),
        "hot_state": target["hot_state"],
        "cold_state": cold_state,
        "metadata": target.get("metadata"),
    }


@app.get("/internal/v2/checkpoints", response_model=CheckpointListResponse)
async def list_checkpoints(
    request: Request,
    session_id: str = Query(description="会话 ID"),
    limit: int = Query(default=20, ge=1, le=100, description="返回数量上限"),
    offset: int = Query(default=0, ge=0, description="偏移量"),
    type: str | None = Query(default=None, description="按类型过滤"),
):
    """查询版本链列表 (§3.3)。"""
    from uuid import UUID

    from reqradar.kernel.models import Checkpoint as CheckpointModel

    session = None
    try:
        session = request.app.state.sync_db_session_factory()
        # 构造过滤条件
        filters = [CheckpointModel.session_id == UUID(session_id)]
        if type is not None:
            filters.append(CheckpointModel.type == type)

        # 先查总数（分页元数据）
        total = (
            session.execute(
                select(func.count()).select_from(CheckpointModel).where(*filters)
            ).scalar()
            or 0
        )

        # 分页查询，按 created_at DESC 排序
        stmt = (
            select(CheckpointModel)
            .where(*filters)
            .order_by(CheckpointModel.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        results = session.execute(stmt).scalars().all()
        has_more = offset + limit < total

        return CheckpointListResponse(
            session_id=session_id,
            total=total,
            items=[
                CheckpointListItem(
                    checkpoint_id=str(cp.checkpoint_id),
                    version=cp.version,
                    type=cp.type,
                    state_summary=cp.state_summary or {},
                )
                for cp in results
            ],
            has_more=has_more,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("查询 checkpoint 列表失败: %s", e)
        raise _http_error(
            503,
            "CHECKPOINT_STORE_UNAVAILABLE",
            "持久化存储查询失败",
            {"session_id": session_id},
        ) from e
    finally:
        if session:
            session.close()


@app.get("/internal/v2/checkpoints/{session_id}/diff", response_model=CheckpointDiffResponse)
async def diff_checkpoints(
    session_id: str,
    request: Request,
    from_version: int = Query(alias="from", description="起始版本"),
    to_version: int = Query(alias="to", description="目标版本"),
):
    """比较两个版本的差异 (§3.4)。"""
    from uuid import UUID

    from reqradar.kernel.models import Checkpoint as CheckpointModel

    session = None
    try:
        session = request.app.state.sync_db_session_factory()
        # 查询版本区间内的 checkpoints，按版本升序返回差异链
        stmt = (
            select(CheckpointModel)
            .where(
                CheckpointModel.session_id == UUID(session_id),
                CheckpointModel.version >= from_version,
                CheckpointModel.version <= to_version,
            )
            .order_by(CheckpointModel.version.asc())
        )
        results = session.execute(stmt).scalars().all()

        if not results:
            raise _http_error(
                404,
                "CHECKPOINT_NOT_FOUND",
                f"Session {session_id} 在版本 {from_version}-{to_version} 范围内无 Checkpoint",
            )

        return CheckpointDiffResponse(
            from_version=from_version,
            to_version=to_version,
            diffs=[
                CheckpointDiffVersionItem(
                    version=cp.version,
                    type=cp.type,
                    diff=cp.diff,
                )
                for cp in results
            ],
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("查询 checkpoint diff 失败: %s", e)
        raise _http_error(
            503,
            "CHECKPOINT_STORE_UNAVAILABLE",
            "持久化存储查询失败",
            {"session_id": session_id},
        ) from e
    finally:
        if session:
            session.close()


# ── 向量检索 (§3.5) ─────────────────────────────────────────────────────


@app.post("/internal/v2/search/vector", response_model=VectorSearchResponse)
async def search_vector(req: VectorSearchRequest, request: Request):
    """向量检索 (§3.5) — PgVectorStore 查询。"""
    start_time = time.monotonic()

    store = request.app.state.vector_store
    if store is None:
        logger.warning("向量检索: PgVectorStore 不可用，返回空结果")
        return VectorSearchResponse(results=[], query_time_ms=0)

    logger.info(
        "向量检索: project=%s collection=%s query=%s top_k=%d",
        req.project_id,
        req.collection,
        req.query_text[:50],
        req.top_k,
    )

    # 按 collection 切换集合
    if req.collection != store._collection_name:
        try:
            from reqradar.index_svc.vector_store import PgVectorStore

            store = PgVectorStore(
                db_session_factory=request.app.state.db_session_factory,
                collection_name=req.collection,
            )
        except Exception:
            return VectorSearchResponse(results=[], query_time_ms=0)

    try:
        search_results = await store.search(
            query=req.query_text,
            top_k=req.top_k,
            project_id=req.project_id,
        )
    except Exception as e:
        logger.warning("向量检索执行失败: %s", e)
        return VectorSearchResponse(results=[], query_time_ms=0)

    elapsed_ms = int((time.monotonic() - start_time) * 1000)

    items = [
        VectorSearchResultItem(
            id=r.id,
            content=r.content,
            metadata=r.metadata or {},
            score=1.0 - r.distance,
        )
        for r in search_results
    ]

    return VectorSearchResponse(results=items, query_time_ms=elapsed_ms)


# ── Graph 端点 ──────────────────────────────────────────────


@app.get("/internal/v2/code-graph/neighbors")
async def graph_neighbors(
    project_id: str = Query(...),
    node_id: str = Query(...),
    depth: int = Query(1),
    db: AsyncSession = Depends(get_db),  # noqa: B008
):
    """查询知识图谱节点邻居 (I-01 §8)。"""
    from sqlalchemy import or_

    from reqradar.kernel.models import CodeDependency, CodeModule

    # 获取节点本身（必须归属请求项目，避免跨项目代码图枚举）
    node = await db.execute(
        select(CodeModule).where(CodeModule.id == node_id, CodeModule.project_id == project_id)
    )
    node = node.scalars().first()
    if not node:
        raise HTTPException(status_code=404, detail="节点不存在")

    neighbors = []
    # 使用字符串集合做去重，兼容 SQLite(返回 str) 与 PostgreSQL(返回 UUID)
    visited = {node_id}
    # 按层 BFS：current_layer 为当前层节点 ID（字符串），current_depth 为当前层深度
    current_layer = [node_id]
    current_depth = 0

    while current_layer and current_depth < depth:
        layer_id_set = set(current_layer)

        # 一次批量查当前层所有节点的依赖（无向：source 或 target 命中当前层）
        deps = await db.execute(
            select(CodeDependency).where(
                CodeDependency.project_id == project_id,
                or_(
                    CodeDependency.source_module_id.in_(current_layer),
                    CodeDependency.target_module_id.in_(current_layer),
                ),
            )
        )
        all_deps = deps.scalars().all()

        # 第一遍：收集未访问的下一层节点 ID，并记录首次发现它的依赖
        discovered: list[tuple[str, object]] = []  # (next_id_str, dep)
        next_ids: set = set()  # UUID 对象，用于批量查 CodeModule
        for dep in all_deps:
            source_str = str(dep.source_module_id)
            target_str = str(dep.target_module_id)
            if source_str in layer_id_set:
                next_id_str = target_str
                next_id = dep.target_module_id
            else:
                next_id_str = source_str
                next_id = dep.source_module_id
            if next_id_str not in visited:
                visited.add(next_id_str)
                discovered.append((next_id_str, dep))
                next_ids.add(next_id)

        # 一次批量查下一层所有 CodeModule
        module_map: dict = {}
        if next_ids:
            modules = await db.execute(
                select(CodeModule).where(
                    CodeModule.id.in_(next_ids), CodeModule.project_id == project_id
                )
            )
            module_map = {str(m.id): m for m in modules.scalars()}

        # 第二遍：按发现顺序构造邻居数据，并收集下一层节点
        next_layer: list = []
        for next_id_str, dep in discovered:
            neighbor_node = module_map.get(next_id_str)
            if neighbor_node:
                neighbors.append(
                    {
                        "id": str(neighbor_node.id),
                        "name": neighbor_node.short_name,
                        "type": neighbor_node.module_type,
                        "file_path": neighbor_node.file_path,
                        "relationship": dep.dep_type,
                    }
                )
                next_layer.append(next_id_str)

        current_layer = next_layer
        current_depth += 1

    return {
        "project_id": project_id,
        "node_id": node_id,
        "node_name": node.short_name,
        "neighbors": neighbors,
    }


@app.get("/internal/v2/code-graph/path")
async def graph_path(
    project_id: str = Query(...),
    source_id: str = Query(...),
    target_id: str = Query(...),
    db: AsyncSession = Depends(get_db),  # noqa: B008
):
    """查询两节点间路径 (I-01 §8)。"""
    from sqlalchemy import or_

    from reqradar.kernel.models import CodeDependency, CodeModule

    # 验证起始节点和目标节点存在且属于请求项目
    source_node = await db.execute(
        select(CodeModule).where(CodeModule.id == source_id, CodeModule.project_id == project_id)
    )
    source_node = source_node.scalars().first()
    target_node = await db.execute(
        select(CodeModule).where(CodeModule.id == target_id, CodeModule.project_id == project_id)
    )
    target_node = target_node.scalars().first()

    if not source_node or not target_node:
        raise HTTPException(status_code=404, detail="起始或目标节点不存在")

    # BFS 按层批量查询依赖查找最短路径
    # parent_map: child_id_str -> parent_id_str
    parent_map: dict = {source_id: None}
    current_layer: list = [source_id]
    found = source_id == target_id

    while current_layer and not found:
        layer_id_set = set(current_layer)

        # 一次批量查当前层所有节点的依赖
        deps = await db.execute(
            select(CodeDependency).where(
                CodeDependency.project_id == project_id,
                or_(
                    CodeDependency.source_module_id.in_(current_layer),
                    CodeDependency.target_module_id.in_(current_layer),
                ),
            )
        )
        all_deps = deps.scalars().all()

        next_layer: list = []
        for dep in all_deps:
            # 确定当前层的端点与对端节点（字符串形式，兼容 SQLite/PostgreSQL）
            source_str = str(dep.source_module_id)
            target_str = str(dep.target_module_id)
            if source_str in layer_id_set:
                current_endpoint = source_str
                next_id_str = target_str
            else:
                current_endpoint = target_str
                next_id_str = source_str

            if next_id_str not in parent_map:
                parent_map[next_id_str] = current_endpoint
                if next_id_str == target_id:
                    found = True
                    break
                next_layer.append(next_id_str)

        if not found:
            current_layer = next_layer

    if not found:
        return {
            "project_id": project_id,
            "source_id": source_id,
            "target_id": target_id,
            "path": [],
        }

    # 回溯路径节点 ID（字符串）
    path_ids: list = []
    curr = target_id
    while curr is not None:
        path_ids.append(curr)
        curr = parent_map.get(curr)

    # 一次批量查路径上所有 CodeModule
    node_map: dict = {}
    if path_ids:
        nodes_result = await db.execute(
            select(CodeModule).where(
                CodeModule.id.in_(path_ids), CodeModule.project_id == project_id
            )
        )
        node_map = {str(n.id): n for n in nodes_result.scalars()}

    path = []
    for node_id_str in path_ids:
        node = node_map.get(node_id_str)
        if node:
            path.append(
                {
                    "id": str(node.id),
                    "name": node.short_name,
                    "type": node.module_type,
                    "file_path": node.file_path,
                }
            )

    path.reverse()
    return {
        "project_id": project_id,
        "source_id": source_id,
        "target_id": target_id,
        "path": path,
    }


@app.get("/internal/v2/code-graph/subgraph")
async def graph_subgraph(
    project_id: str = Query(...),
    center_id: str = Query(...),
    radius: int = Query(2),
    db: AsyncSession = Depends(get_db),  # noqa: B008
):
    """查询子图 (I-01 §8)。"""
    from sqlalchemy import or_

    from reqradar.kernel.models import CodeDependency, CodeModule

    # 获取中心节点（必须归属请求项目）
    center_node = await db.execute(
        select(CodeModule).where(CodeModule.id == center_id, CodeModule.project_id == project_id)
    )
    center_node = center_node.scalars().first()
    if not center_node:
        raise HTTPException(status_code=404, detail="中心节点不存在")

    nodes = []
    edges = []
    # 使用字符串集合做去重，兼容 SQLite(返回 str) 与 PostgreSQL(返回 UUID)
    visited_nodes = {center_id}
    # 已加入 edges 的依赖 ID 集合，避免同层或跨层重复添加同一条边
    seen_edge_ids: set = set()

    # 先添加中心节点
    nodes.append(
        {
            "id": str(center_node.id),
            "name": center_node.short_name,
            "type": center_node.module_type,
            "file_path": center_node.file_path,
            "is_center": True,
        }
    )

    # 按层 BFS：current_layer 为当前层节点 ID（字符串），current_depth 为当前层深度
    current_layer = [center_id]
    current_depth = 0

    while current_layer and current_depth < radius:
        layer_id_set = set(current_layer)

        # 一次批量查当前层所有节点的依赖
        deps = await db.execute(
            select(CodeDependency).where(
                CodeDependency.project_id == project_id,
                or_(
                    CodeDependency.source_module_id.in_(current_layer),
                    CodeDependency.target_module_id.in_(current_layer),
                ),
            )
        )
        all_deps = deps.scalars().all()

        # 第一遍：收集未访问的下一层节点 ID
        discovered: list[tuple[str, object]] = []  # (next_id_str, dep)
        next_ids: set = set()  # UUID 对象，用于批量查 CodeModule
        for dep in all_deps:
            source_str = str(dep.source_module_id)
            target_str = str(dep.target_module_id)
            if source_str in layer_id_set:
                next_id_str = target_str
                next_id = dep.target_module_id
            else:
                next_id_str = source_str
                next_id = dep.source_module_id
            if next_id_str not in visited_nodes:
                visited_nodes.add(next_id_str)
                discovered.append((next_id_str, dep))
                next_ids.add(next_id)

        # 一次批量查下一层所有 CodeModule
        module_map: dict = {}
        if next_ids:
            modules = await db.execute(
                select(CodeModule).where(
                    CodeModule.id.in_(next_ids), CodeModule.project_id == project_id
                )
            )
            module_map = {str(m.id): m for m in modules.scalars()}

        # 第二遍：为本层所有依赖添加边（按 dep.id 去重，避免跨层重复）
        for dep in all_deps:
            dep_id_str = str(dep.id)
            if dep_id_str not in seen_edge_ids:
                seen_edge_ids.add(dep_id_str)
                edges.append(
                    {
                        "source": str(dep.source_module_id),
                        "target": str(dep.target_module_id),
                        "type": dep.dep_type,
                    }
                )

        # 第三遍：按发现顺序为新发现的节点添加数据，并收集下一层
        next_layer: list = []
        for next_id_str, _dep in discovered:
            next_node = module_map.get(next_id_str)
            if next_node:
                nodes.append(
                    {
                        "id": str(next_node.id),
                        "name": next_node.short_name,
                        "type": next_node.module_type,
                        "file_path": next_node.file_path,
                        "is_center": False,
                    }
                )
                next_layer.append(next_id_str)

        current_layer = next_layer
        current_depth += 1

    return {
        "project_id": project_id,
        "center_id": center_id,
        "nodes": nodes,
        "edges": edges,
    }
