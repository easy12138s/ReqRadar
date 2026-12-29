"""API-Service BFF — 纯代理层，将请求转发至下游服务。"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import os
import subprocess
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import unquote, urlsplit

import httpx
from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request, UploadFile, WebSocket
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from reqradar.kernel.url_safety import UnsafeUrlError, blocked_host, validate_public_url
from services.api import (
    authz,
    code_links,
    cognition_view,
    knowledge_proxy,
    project_profile,
    requirement_code_link_sync,
)
from services.api.client import ServiceClient

logger = logging.getLogger(__name__)

service_client = ServiceClient()
_start_time: float = 0.0


# ---------------------------------------------------------------------------
# Pydantic 请求/响应模型
# ---------------------------------------------------------------------------


class CreateSessionRequest(BaseModel):
    """创建会话请求（C-04 §4.1）。"""

    project_id: str = Field(description="关联项目 ID")
    requirement_text: str = Field(default="", description="需求文本")
    config: dict | None = Field(default=None, description="会话配置")


class StartSessionRequest(BaseModel):
    """启动/恢复会话请求（C-04 §4.1.2）。"""

    resume_from: int | None = Field(default=None, description="Checkpoint 版本号，null 从头开始")
    requirement_text: str | None = Field(default=None, description="覆盖创建时保存的需求文本")
    config: dict | None = Field(default=None, description="覆盖创建时保存的运行配置")


class VerifyEvidenceRequest(BaseModel):
    """验证证据请求（C-04 §4.2.3）。"""

    verified_by: str = Field(description="验证者标识：auto 或 human:{user_id}")


class GenerateReportRequest(BaseModel):
    """报告生成请求。"""

    session_id: str = Field(description="Session ID")
    template_id: str | None = Field(default=None, description="模板 ID")
    output_format: str = Field(default="markdown", description="输出格式")


class KnowledgeSearchRequest(BaseModel):
    """知识语义检索请求（C-04 §4.5.2）。"""

    query: str = Field(description="语义检索查询文本")
    knowledge_types: list[str] | None = Field(default=None, description="限制检索的知识类型")
    freshness: str | None = Field(default=None, description="新鲜度过滤")
    min_confidence: float | None = Field(default=None, description="最低置信度")
    min_score: float | None = Field(default=None, ge=0.0, le=1.0, description="最低相似度阈值")
    top_k: int | None = Field(default=None, description="返回条数")


class KnowledgeUpdateRequest(BaseModel):
    """知识更新请求（C-04 §4.5.4）。"""

    knowledge_type: str = Field(description="知识类型")
    patch: dict = Field(description="补丁内容")
    evidence_ref: str | None = Field(default=None, description="证据引用 ID")
    session_id: str | None = Field(default=None, description="触发会话 ID")


class DeprecateKnowledgeRequest(BaseModel):
    """废弃知识请求（C-04 §4.5.5）。"""

    knowledge_type: str = Field(description="知识类型")
    reason: str = Field(description="废弃原因")


class KnowledgeBatchApproveRequest(BaseModel):
    """审批通过请求。"""

    review_comment: str | None = Field(default=None, description="审批意见")


class KnowledgeBatchRejectRequest(BaseModel):
    """审批拒绝请求。"""

    review_comment: str = Field(description="拒绝原因")


class KnowledgeBatchProcessRequest(BaseModel):
    """批量审批请求（approve/reject/auto）。"""

    action: str = Field(description="动作: auto/approve/reject")
    review_comment: str | None = Field(default=None, description="审批意见")
    batch_ids: list[str] | None = Field(default=None, description="指定批次 ID 列表")
    submission_id: str | None = Field(default=None, description="按提交分组 ID 处理")
    limit: int = Field(default=200, ge=1, le=200, description="最大处理批次数")


class KnowledgeVerifyRequest(BaseModel):
    """人工验证知识请求。"""

    note: str | None = Field(default=None, description="验证备注")


class KnowledgeRestoreRequest(BaseModel):
    """恢复知识历史版本请求。"""

    version: int = Field(ge=1, description="目标历史版本号")
    operation_id: str | None = Field(default=None, description="幂等操作标识")


class KnowledgeNodeUpdateRequest(BaseModel):
    """节点更新候选请求（body 白名单）。"""

    base_version: int = Field(ge=1, description="基线版本号")
    operation_id: str | None = Field(default=None, description="幂等操作标识")
    title: str | None = Field(default=None, description="标题")
    content: str | None = Field(default=None, description="正文")
    properties: dict | None = Field(default=None, description="类型属性整体替换")
    tags: list[str] | None = Field(default=None, description="标签")
    source: dict | None = Field(default=None, description="来源信息")


class KnowledgeEdgeCreateRequest(BaseModel):
    """知识关系创建候选请求。"""

    operation_id: str | None = Field(default=None, description="幂等操作标识")
    from_ref: str = Field(description="起点节点 ID")
    to_ref: str = Field(description="终点节点 ID")
    edge_type: str = Field(description="关系类型")
    properties: dict = Field(default_factory=dict, description="关系属性")


class KnowledgeNodeCreateRequest(BaseModel):
    """节点创建候选请求（如业务 ModuleProfile）。"""

    entity_type: str = Field(default="ModuleProfile", description="节点类型")
    operation_id: str | None = Field(default=None, description="幂等操作标识")
    title: str = Field(description="标题")
    content: str | None = Field(default=None, description="正文")
    properties: dict = Field(default_factory=dict, description="类型属性")
    tags: list[str] = Field(default_factory=list, description="标签")
    source: dict | None = Field(default=None, description="来源信息")


class KnowledgeReindexRequest(BaseModel):
    """知识向量重建请求。"""

    node_ids: list[str] | None = Field(default=None, description="指定节点 ID 列表")
    batch_size: int | None = Field(default=None, ge=1, le=500, description="批大小")


class CreateProjectRequest(BaseModel):
    """创建项目请求。"""

    name: str = Field(description="项目名称")
    description: str = Field(default="", description="项目描述")
    source_type: str = Field(default="empty", description="来源类型: git/local/upload/empty")
    source_config: dict | None = Field(default=None, description="来源配置")


class UpdateProjectRequest(BaseModel):
    """更新项目请求。"""

    name: str | None = Field(default=None, description="项目名称")
    description: str | None = Field(default=None, description="项目描述")
    source_config: dict | None = Field(default=None, description="来源配置")


class ProjectSourceRequest(BaseModel):
    """项目数据源配置请求。"""

    source_key: str = Field(description="数据源键（作为 <repo>/<path> 路径前缀）")
    source_type: str = Field(description="类型: git/local/upload")
    location: str = Field(description="仓库地址或本地路径（受运行时允许根目录约束）")
    branch: str | None = Field(default=None, description="分支")
    pinned_commit: str | None = Field(default=None, description="固定 commit SHA")
    include_patterns: list[str] = Field(default_factory=list, description="包含 glob")
    exclude_patterns: list[str] = Field(default_factory=list, description="排除 glob")
    index_git: bool = Field(default=True, description="是否摄取 Git 历史")
    is_active: bool = Field(default=True, description="是否启用")


class ProjectSourceUpdateRequest(BaseModel):
    """项目数据源更新请求（字段均为可选）。"""

    location: str | None = Field(default=None)
    branch: str | None = Field(default=None)
    pinned_commit: str | None = Field(default=None)
    include_patterns: list[str] | None = Field(default=None)
    exclude_patterns: list[str] | None = Field(default=None)
    index_git: bool | None = Field(default=None)
    is_active: bool | None = Field(default=None)


class CognitionBuildTaskRequest(BaseModel):
    """认知构建任务创建请求。"""

    options: dict = Field(default_factory=dict, description="构建选项")
    idempotency_key: str | None = Field(default=None, description="幂等键")
    trigger: str = Field(default="manual", description="触发来源")


class EvaluationTaskRequest(BaseModel):
    """评测任务创建/更新请求。"""

    task_key: str = Field(description="任务唯一键")
    category: str = Field(description="类别")
    title: str = Field(description="标题")
    prompt: str = Field(description="变更任务题面（禁止泄露答案路径/commit）")
    difficulty: str = Field(default="medium")
    split: str = Field(default="dev", description="dev / holdout")
    status: str = Field(default="draft", description="draft / reviewed / locked")
    repo_scope: list[str] = Field(default_factory=list)
    snapshot_ref: dict = Field(default_factory=dict)
    source_provenance: dict = Field(default_factory=dict)
    gold_items: list[dict] = Field(default_factory=list)
    negative_examples: list[dict] = Field(default_factory=list)
    rubric: dict = Field(default_factory=dict)
    exclusion_list: list[str] = Field(default_factory=list)


class EvaluationTaskUpdateRequest(BaseModel):
    """评测任务部分更新请求：只更新显式提交的字段。"""

    task_key: str | None = None
    category: str | None = None
    title: str | None = None
    prompt: str | None = None
    difficulty: str | None = None
    split: str | None = None
    status: str | None = None
    repo_scope: list[str] | None = None
    snapshot_ref: dict | None = None
    source_provenance: dict | None = None
    gold_items: list[dict] | None = None
    negative_examples: list[dict] | None = None
    rubric: dict | None = None
    exclusion_list: list[str] | None = None


class EvaluationPackRequest(BaseModel):
    """评测任务包导入请求。"""

    tasks: list[EvaluationTaskRequest] = Field(default_factory=list)


class EvaluationRunRequest(BaseModel):
    """评测运行记录请求。"""

    task_id: str = Field(description="评测任务 ID")
    arm: str = Field(description="组别 A/B/C")
    repeat_index: int = Field(default=1, ge=1)
    status: str = Field(default="succeeded")
    model: str | None = None
    harness_version: str | None = Field(default=None, max_length=64)
    config: dict = Field(default_factory=dict)
    output: dict = Field(default_factory=dict)
    trace: dict = Field(default_factory=dict)
    tokens: int = Field(default=0, ge=0)
    duration_ms: int = Field(default=0, ge=0)
    score: dict = Field(default_factory=dict)


class ProjectResponse(BaseModel):
    """项目响应。"""

    id: str = Field(description="项目 ID")
    name: str = Field(description="项目名称")
    description: str | None = Field(description="项目描述")
    source_type: str | None = Field(description="来源类型")
    status: str = Field(description="项目状态")
    repo_path: str | None = Field(description="仓库路径")
    owner_id: str | None = Field(description="所有者 ID")
    profile_data: dict | None = Field(description="项目画像数据")
    indexed_at: str | None = Field(description="最后索引时间")
    created_at: str = Field(description="创建时间")
    updated_at: str = Field(description="更新时间")


class ProjectListResponse(BaseModel):
    """项目列表响应。"""

    items: list[ProjectResponse] = Field(description="项目列表")
    total: int = Field(description="总数")
    stats: dict[str, dict] | None = Field(
        default=None,
        description="项目统计映射 {project_id: {session_count, knowledge_count, release_count}}",
    )


# ---------------------------------------------------------------------------
# 认证依赖
# ---------------------------------------------------------------------------


async def get_current_user(request: Request) -> dict:
    """从 Authorization 头提取 JWT，通过 auth-service 验证。"""
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail={"error": {"code": "AUTHENTICATION_REQUIRED", "message": "缺少认证 Token"}},
        )
    token = auth[7:]
    try:
        result = await service_client.verify_token(token)
    except httpx.HTTPError as exc:
        logger.error("auth-service 调用失败: %s", exc)
        raise HTTPException(
            status_code=503,
            detail={"error": {"code": "AUTH_SERVICE_UNAVAILABLE", "message": "认证服务不可用"}},
        ) from exc
    if not result.get("valid"):
        raise HTTPException(
            status_code=401,
            detail={
                "error": {
                    "code": "TOKEN_INVALID",
                    "message": result.get("error", "Token 无效"),
                }
            },
        )
    user = dict(result.get("user", {}) or {})
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is not None:
        try:
            async with factory() as db_session:
                await authz.attach_project_scope(db_session, user)
        except Exception as exc:  # noqa: BLE001 - 授权加载失败必须 fail-closed
            logger.error("加载用户项目权限失败，拒绝普通用户访问: %s", exc)
            if not authz.is_admin_user(user):
                user["project_scope"] = []
                user["project_roles"] = {}
    elif not authz.is_admin_user(user) and "project_scope" not in user:
        user["project_scope"] = []
        user["project_roles"] = {}
    return user


def _extract_jwt(request: Request) -> str | None:
    """从请求头提取原始 JWT 字符串。"""
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return None


async def _proxy_error(exc: httpx.HTTPStatusError) -> HTTPException:
    """将下游 HTTP 错误转换为统一格式的 HTTPException。

    下游 FastAPI 错误格式为 {"detail": {...}}，提取内层 detail 避免双重嵌套。
    """
    resp = exc.response
    try:
        body = resp.json()
    except Exception as e:
        body = {"error": {"code": "DOWNSTREAM_ERROR", "message": resp.text, "detail": str(e)}}
    # 下游 FastAPI HTTPException 会把 detail 包装在 {"detail": ...} 中，提取内层避免嵌套
    if isinstance(body, dict) and "detail" in body and isinstance(body["detail"], (dict, str)):
        body = body["detail"]
    return HTTPException(status_code=resp.status_code, detail=body)


async def _authorize_session(
    user: dict,
    session_id: str,
    jwt: str | None,
    *,
    write: bool = False,
) -> None:
    """按 Session 所属项目执行项目级授权（admin 直接放行，非 admin 回查 Session 归属）。"""
    if authz.is_admin_user(user):
        return
    try:
        data = await service_client.get_session(session_id, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc
    project_id = str((data or {}).get("project_id") or "")
    if not project_id:
        raise HTTPException(
            status_code=403,
            detail={"error": {"code": "PROJECT_FORBIDDEN", "message": "无法确认会话所属项目"}},
        )
    authz.require_project_access(user, project_id, write=write, action="访问会话")


async def _authorize_report_task(
    session: AsyncSession, user: dict, task_id: str, *, action: str = "访问报告"
) -> None:
    """按报告任务关联 Session 所属项目执行项目级授权。"""
    if authz.is_admin_user(user):
        return
    from uuid import UUID

    from reqradar.kernel.models import CognitiveSession, OutputTask

    task = await session.get(OutputTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="报告任务不存在")
    try:
        session_uuid = UUID(str(task.session_id))
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=404, detail="报告任务不存在") from exc
    session_row = await session.get(CognitiveSession, session_uuid)
    project_id = str(session_row.project_id) if session_row and session_row.project_id else ""
    if not project_id:
        raise HTTPException(
            status_code=403,
            detail={"error": {"code": "PROJECT_FORBIDDEN", "message": "无法确认报告所属项目"}},
        )
    authz.require_project_access(user, project_id, action=action)


async def _accessible_active_project_ids(session: AsyncSession, user: dict) -> list[str]:
    from reqradar.kernel.models import Project

    project_ids = [
        str(pid)
        for pid in (
            await session.execute(select(Project.id).where(Project.is_active == True))  # noqa: E712
        )
        .scalars()
        .all()
    ]
    allowed = authz.allowed_project_ids(user)
    if allowed is None:
        return project_ids
    return [pid for pid in project_ids if pid in allowed]


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _start_time
    _start_time = time.time()

    # 初始化 DB session factory（项目管理 CRUD 直连 PG）
    database_url = os.environ.get("DATABASE_URL", "sqlite+aiosqlite:///./reqradar_dev.db")
    from reqradar.kernel.database import create_engine, create_session_factory

    engine = create_engine(database_url)
    app.state.db_session_factory = create_session_factory(engine)

    logger.info("API-Service BFF 启动")
    yield
    await service_client.close()
    await knowledge_proxy.knowledge_client.close()
    await engine.dispose()
    logger.info("API-Service BFF 关闭")


# ---------------------------------------------------------------------------
# FastAPI App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="ReqRadar API-Service (BFF)",
    version="2.0.0",
    lifespan=lifespan,
)

from fastapi.middleware.cors import CORSMiddleware

from reqradar.kernel.observability import (
    configure_service_logging,
    observe_request,
)

configure_service_logging("api-service")
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    return await observe_request(request, call_next, service="api-service")


@app.get("/metrics")
async def metrics():
    """Prometheus 指标（内网可达）。"""
    try:
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
        from starlette.responses import Response

        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
    except Exception:  # noqa: BLE001
        from starlette.responses import PlainTextResponse

        return PlainTextResponse("", media_type="text/plain")


CurrentUser = Annotated[dict, Depends(get_current_user)]


async def get_db_session(request: Request) -> AsyncSession:
    """获取数据库会话（项目管理 CRUD）。"""
    factory = request.app.state.db_session_factory
    async with factory() as session:
        yield session


DBSession = Annotated[AsyncSession, Depends(get_db_session)]


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@app.get("/health")
async def health():
    """本地健康检查，无需认证。"""
    return {
        "status": "ok",
        "service": "api",
        "uptime_seconds": int(time.time() - _start_time),
    }


# ---------------------------------------------------------------------------
# Session 路由（C-04 §4.1）
# ---------------------------------------------------------------------------


@app.post("/api/v2/sessions", status_code=201)
async def create_session(
    req: CreateSessionRequest,
    request: Request,
    user: CurrentUser,
):
    """创建认知会话。"""
    jwt = _extract_jwt(request)
    authz.require_project_access(user, req.project_id, write=True, action="创建分析会话")
    user_id = str(user.get("user_id") or "system")
    try:
        return await service_client.create_session(
            req.project_id, req.requirement_text, req.config, user_id, jwt
        )
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/sessions")
async def list_sessions(
    request: Request,
    user: CurrentUser,
    status: str | None = Query(default=None, description="按状态过滤"),
    limit: int = Query(default=50, ge=1, le=200, description="返回条数上限"),
    project_id: str | None = Query(default=None, description="按项目过滤"),
):
    """列出认知会话（普通用户仅能看到有权项目内的会话）。"""
    jwt = _extract_jwt(request)
    project_ids_filter: list[str] | None = None
    if project_id:
        authz.require_project_access(user, project_id, action="查看会话")
    else:
        allowed = authz.allowed_project_ids(user)
        if allowed is not None:
            if not allowed:
                return {"sessions": []}
            project_ids_filter = sorted(allowed)
    try:
        return await service_client.list_sessions(
            status=status,
            limit=limit,
            project_id=project_id,
            jwt=jwt,
            project_ids=project_ids_filter,
        )
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.post("/api/v2/sessions/{session_id}/start")
async def start_session(
    session_id: str,
    req: StartSessionRequest,
    request: Request,
    user: CurrentUser,
):
    """启动或恢复会话。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt, write=True)
    try:
        return await service_client.start_session(
            session_id,
            req.resume_from,
            req.requirement_text,
            req.config,
            jwt,
        )
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/sessions/{session_id}")
async def get_session(
    session_id: str,
    request: Request,
    user: CurrentUser,
):
    """查询会话状态。"""
    jwt = _extract_jwt(request)
    try:
        data = await service_client.get_session(session_id, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc
    if not authz.is_admin_user(user):
        project_id = str((data or {}).get("project_id") or "")
        authz.require_project_access(user, project_id, action="查看会话")
    return data


@app.post("/api/v2/sessions/{session_id}/cancel", status_code=202)
async def cancel_session(
    session_id: str,
    request: Request,
    user: CurrentUser,
):
    """取消会话。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt, write=True)
    try:
        return await service_client.cancel_session(session_id, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.post("/api/v2/sessions/{session_id}/checkpoint")
async def trigger_checkpoint(
    session_id: str,
    request: Request,
    user: CurrentUser,
):
    """手动触发检查点。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt, write=True)
    try:
        return await service_client.create_checkpoint(session_id, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/sessions/{session_id}/events")
async def get_events(
    session_id: str,
    request: Request,
    user: CurrentUser,
    type: str | None = Query(default=None, description="事件类型过滤"),
    level: str | None = Query(default=None, description="事件级别过滤"),
    since: int | None = Query(default=None, description="起始序列号"),
    limit: int = Query(default=100, description="返回条数上限"),
):
    """查询会话事件流。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt)
    params: dict = {}
    if type is not None:
        params["type"] = type
    if level is not None:
        params["level"] = level
    if since is not None:
        params["since"] = since
    params["limit"] = limit
    try:
        return await service_client.get_events(session_id, params, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


def _validate_last_event_id(raw: str) -> str:
    """校验 last_event_id 格式，非法则回退为 "0"。

    Redis Stream entry_id 格式为 ``<milliseconds>-<sequence>``，
    也接受特殊值 "0"（从头回放）和 "$"（仅新事件）。
    非法值会导致 xread 报错，必须先过滤。
    """
    if raw in ("0", "$"):
        return raw
    parts = raw.split("-")
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        return raw
    return "0"


async def _ws_user_can_access_session(websocket: WebSocket, session_id: str, user_info) -> bool:
    """WebSocket 连接授权：校验用户有效且为 Session 所属项目 owner/成员或全局 admin。"""
    from uuid import UUID

    from sqlalchemy import select

    from reqradar.kernel.models import CognitiveSession, Project, ProjectMember, User

    payload = user_info.get("user") if isinstance(user_info, dict) else {}
    if not isinstance(payload, dict) or not payload:
        payload = user_info if isinstance(user_info, dict) else {}
    raw_user_id = str(payload.get("user_id") or payload.get("sub") or "")
    factory = getattr(websocket.app.state, "db_session_factory", None)
    if factory is None:
        return False
    try:
        uid = UUID(raw_user_id)
        sid = UUID(session_id)
    except (ValueError, TypeError):
        return False
    try:
        async with factory() as db:
            db_user = await db.get(User, uid)
            if db_user is None or not db_user.is_active:
                return False
            if db_user.is_superuser:
                return True
            session_row = await db.get(CognitiveSession, sid)
            if session_row is None or session_row.project_id is None:
                return False
            project = await db.get(Project, session_row.project_id)
            if project is None or not project.is_active:
                return False
            if project.owner_id is not None and str(project.owner_id) == str(uid):
                return True
            member = (
                await db.execute(
                    select(ProjectMember.id).where(
                        ProjectMember.project_id == session_row.project_id,
                        ProjectMember.user_id == uid,
                    )
                )
            ).first()
            return member is not None
    except Exception as exc:  # noqa: BLE001 - 授权查询失败 fail-closed
        logger.warning("WebSocket 会话授权检查失败: %s", exc)
        return False


@app.websocket("/api/v2/sessions/{session_id}/ws")
async def session_ws(websocket: WebSocket, session_id: str):
    """WebSocket 实时事件推送 — 订阅 Redis Stream。"""
    # JWT 认证
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=4003, reason="缺少认证 token")
        return

    # 验证 JWT
    jwt_secret = os.environ.get("JWT_SECRET", "")
    try:
        from reqradar.infrastructure.auth import decode_jwt_token

        user_info = decode_jwt_token(token, jwt_secret)
        if isinstance(user_info, dict) and not user_info.get("valid", True):
            await websocket.close(code=4003, reason="Token 无效")
            return
    except Exception as e:
        await websocket.close(code=4003, reason="认证失败: %s" % str(e))
        return

    # 资源授权：校验 Session 所属项目是否属于当前用户（admin 放行）
    if not await _ws_user_can_access_session(websocket, session_id, user_info):
        await websocket.close(code=4403, reason="无权访问该会话")
        return

    await websocket.accept()
    redis_url = os.environ.get("REDIS_URL", "")

    if not redis_url:
        await websocket.send_json({"type": "error", "data": {"message": "Redis 未配置"}})
        await websocket.close()
        return

    try:
        import json

        import redis.asyncio as aioredis

        redis = aioredis.from_url(redis_url, decode_responses=True)
        stream_key = "reqradar:events:%s" % session_id

        # 读取前端传入的 last_event_id（Redis Stream entry_id），支持断线重连续读。
        # 格式：<milliseconds>-<sequence>，或 "0"（从头回放）/"$"（仅新事件）。
        # 首次连接不传该参数，默认 "0" 回放近期历史；重连时由前端传入上次最后一条事件的 id。
        last_event_id_raw = websocket.query_params.get("last_event_id", "0")
        last_id = _validate_last_event_id(last_event_id_raw)

        try:
            while True:
                messages = await redis.xread(
                    {stream_key: last_id},
                    count=10,
                    block=2000,
                )
                if messages:
                    for _stream, entries in messages:
                        for entry_id, data in entries:
                            last_id = entry_id
                            # Redis entry 形如 {"data": "<json string>"}
                            # 解包为扁平 WsEvent 结构，与前端 WsEvent 类型对齐
                            raw = data.get("data", "{}")
                            event_obj = json.loads(raw) if isinstance(raw, str) else raw
                            # 注入 Redis entry_id 作为 id 字段，
                            # 前端保存后用于断线重连时从该 id 之后续读，避免历史回放
                            if isinstance(event_obj, dict):
                                event_obj["id"] = entry_id
                            await websocket.send_json(event_obj)
        except Exception as e:
            logger.warning("WebSocket Redis 订阅异常: session_id=%s, error=%s", session_id, e)
        finally:
            await redis.close()
    except Exception as e:
        logger.warning("WebSocket 连接异常: session_id=%s, error=%s", session_id, e)
    finally:
        with contextlib.suppress(Exception):
            await websocket.close()


# ---------------------------------------------------------------------------
# Evidence 路由（C-04 §4.2）
# ---------------------------------------------------------------------------


@app.get("/api/v2/sessions/{session_id}/evidence")
async def get_evidence(
    session_id: str,
    request: Request,
    user: CurrentUser,
    type: str | None = Query(default=None, description="证据类型过滤"),
    status: str | None = Query(default=None, description="证据状态过滤"),
    dimension: str | None = Query(default=None, description="维度过滤"),
    min_confidence: float | None = Query(default=None, description="最低置信度"),
    context_kind: str | None = Query(default=None, description="上下文类型过滤"),
    limit: int = Query(default=100, description="返回条数上限"),
    offset: int = Query(default=0, description="偏移量"),
):
    """查询会话证据列表。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt)
    params: dict = {"limit": limit, "offset": offset}
    if type is not None:
        params["type"] = type
    if status is not None:
        params["status"] = status
    if dimension is not None:
        params["dimension"] = dimension
    if min_confidence is not None:
        params["min_confidence"] = min_confidence
    if context_kind is not None:
        params["context_kind"] = context_kind
    try:
        return await service_client.get_evidence(session_id, params, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/sessions/{session_id}/evidence/{evidence_id}")
async def get_evidence_detail(
    session_id: str,
    evidence_id: str,
    request: Request,
    user: CurrentUser,
):
    """查询单条证据详情。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt)
    try:
        return await service_client.get_evidence_detail(session_id, evidence_id, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.post("/api/v2/sessions/{session_id}/evidence/{evidence_id}/verify")
async def verify_evidence(
    session_id: str,
    evidence_id: str,
    req: VerifyEvidenceRequest,
    request: Request,
    user: CurrentUser,
):
    """验证证据。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt, write=True)
    try:
        return await service_client.verify_evidence(session_id, evidence_id, req.verified_by, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


# ---------------------------------------------------------------------------
# Dimension 路由（C-04 §4.3）
# ---------------------------------------------------------------------------


@app.get("/api/v2/sessions/{session_id}/dimensions")
async def get_dimensions(
    session_id: str,
    request: Request,
    user: CurrentUser,
):
    """查询维度评估状态。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt)
    try:
        return await service_client.get_dimensions(session_id, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


# ---------------------------------------------------------------------------
# Checkpoint 路由（C-04 §4.4）
# ---------------------------------------------------------------------------


@app.get("/api/v2/sessions/{session_id}/checkpoints")
async def get_checkpoints(
    session_id: str,
    request: Request,
    user: CurrentUser,
    limit: int = Query(default=20, description="返回条数上限"),
    offset: int = Query(default=0, description="偏移量"),
    type: str | None = Query(default=None, description="按类型过滤"),
):
    """查询检查点版本链。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt)
    params: dict = {"limit": limit, "offset": offset}
    if type is not None:
        params["type"] = type
    try:
        return await service_client.get_checkpoints(session_id, params, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/sessions/{session_id}/checkpoints/{version}")
async def get_checkpoint_version(
    session_id: str,
    version: int,
    request: Request,
    user: CurrentUser,
):
    """查询特定版本检查点。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt)
    try:
        return await service_client.get_checkpoint_version(session_id, version, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.post("/api/v2/sessions/{session_id}/checkpoints/{version}/restore")
async def restore_checkpoint(
    session_id: str,
    version: int,
    request: Request,
    user: CurrentUser,
):
    """从检查点恢复。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt, write=True)
    try:
        return await service_client.restore_checkpoint(session_id, version, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/sessions/{session_id}/wiki")
async def get_session_wiki(
    session_id: str,
    request: Request,
    user: CurrentUser,
):
    """只读查询 Session Runtime Wiki（当前任务工作记忆，不写长期知识）。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt)
    try:
        return await service_client.get_session_wiki(session_id, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/sessions/{session_id}/wiki/revisions")
async def get_session_wiki_revisions(
    session_id: str,
    request: Request,
    user: CurrentUser,
):
    """只读查询 Session Runtime Wiki revision 快照列表。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt)
    try:
        return await service_client.get_session_wiki_revisions(session_id, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


# ---------------------------------------------------------------------------
# Knowledge 路由（C-04 §4.5）
# ---------------------------------------------------------------------------


@app.get("/api/v2/projects/{project_id}/knowledge")
async def get_knowledge(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
    freshness: str = Query(default="all", description="新鲜度过滤，all 表示全部"),
    min_confidence: float = Query(default=0.0, description="最低置信度"),
    knowledge_types: str | None = Query(default=None, description="知识类型过滤（逗号分隔）"),
    limit: int = Query(default=200, ge=1, le=200, description="分页大小"),
    offset: int = Query(default=0, ge=0, description="分页偏移"),
):
    """按项目查询知识条目（代理 knowledge-service，支持分页）。"""
    return await knowledge_proxy.list_project_knowledge(
        user,
        project_id,
        freshness=freshness,
        min_confidence=min_confidence,
        knowledge_types=knowledge_types,
        limit=limit,
        offset=offset,
        db=session,
    )


@app.post("/api/v2/projects/{project_id}/knowledge")
async def search_knowledge(
    project_id: str,
    req: KnowledgeSearchRequest,
    session: DBSession,
    user: CurrentUser,
):
    """混合检索项目知识（代理 knowledge-service /search）。"""
    return await knowledge_proxy.search_project_knowledge(
        user, project_id, req.model_dump(exclude_none=True), db=session
    )


class AssetCodeSummaryRequest(BaseModel):
    node_ids: list[str] = Field(default_factory=list)


@app.post("/api/v2/projects/{project_id}/knowledge/asset-code-summary")
async def knowledge_asset_code_summary(
    project_id: str,
    req: AssetCodeSummaryRequest,
    session: DBSession,
    user: CurrentUser,
):
    """知识资产页汇总：代码位置、关联需求、近期提交与待复核状态。"""
    authz.require_project_access(user, project_id, action="查看知识资产")
    return await requirement_code_link_sync.build_asset_code_summary(
        session,
        project_id,
        req.node_ids,
        knowledge_proxy.knowledge_client,
        principal=knowledge_proxy.user_principal(user, project_id=project_id),
    )


@app.post("/api/v2/projects/{project_id}/knowledge/rebuild")
async def rebuild_project_knowledge(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """重建项目知识画像：基于项目运行画像/仓库扫描生成知识候选并提交审批。"""
    from uuid import UUID

    from reqradar.kernel.models import Project

    authz.require_project_access(user, project_id, manage=True, action="重建项目知识")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc

    project = (await session.execute(select(Project).where(Project.id == pid))).scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")

    raw_profile = project.profile_data if isinstance(project.profile_data, dict) else None
    normalized = project_profile.normalize_scan_artifact(raw_profile)
    needs_scan = (
        raw_profile is None
        or normalized is None
        or not normalized.get("modules")
        or project_profile.has_legacy_scan_keys(raw_profile)
        or normalized.get("schema_version") != project_profile.SCAN_SCHEMA_VERSION
    )
    if needs_scan:
        profile = project_profile.scan_repository(project)
        await session.commit()
    else:
        profile = normalized

    return await knowledge_proxy.submit_profile_rebuild(
        user,
        project_id,
        project_name=project.name,
        profile=profile,
    )


@app.get("/api/v2/projects/{project_id}/knowledge/overview")
async def get_knowledge_overview(project_id: str, user: CurrentUser):
    """项目知识可视化总览（节点/边分布、向量就绪、质量、待审与最近变更）。"""
    return await knowledge_proxy.get_project_overview(user, project_id)


@app.get("/api/v2/projects/{project_id}/knowledge/reindex")
async def get_knowledge_reindex_tasks(
    project_id: str,
    user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """查询项目知识向量重建任务列表。"""
    return await knowledge_proxy.list_reindex_tasks(user, project_id, limit=limit, offset=offset)


@app.post("/api/v2/projects/{project_id}/knowledge/reindex", status_code=201)
async def create_knowledge_reindex(
    project_id: str,
    req: KnowledgeReindexRequest,
    user: CurrentUser,
):
    """创建项目知识向量重建任务（全项目或指定节点）。"""
    return await knowledge_proxy.create_reindex_task(
        user, project_id, req.model_dump(exclude_none=True)
    )


@app.get("/api/v2/projects/{project_id}/knowledge/changelog")
async def get_knowledge_changelog(
    project_id: str,
    user: CurrentUser,
    knowledge_type: str | None = Query(default=None, description="按知识类型过滤"),
    knowledge_id: str | None = Query(default=None, description="按知识 ID 过滤"),
    change_type: str | None = Query(default=None, description="按变更类型过滤"),
    actor: str | None = Query(default=None, description="按操作者过滤"),
    scope: str = Query(default="node", description="范围: node=仅节点变更, all=含批次/项目"),
    since: str | None = Query(default=None, description="起始时间"),
    until: str | None = Query(default=None, description="截止时间"),
    limit: int = Query(default=50, description="返回条数上限"),
):
    """查询知识变更日志（代理 knowledge-service 审计查询）。"""
    params: dict = {"limit": limit, "scope": scope}
    if knowledge_type is not None:
        params["knowledge_type"] = knowledge_type
    if knowledge_id is not None:
        params["knowledge_id"] = knowledge_id
    if change_type is not None:
        params["change_type"] = change_type
    if actor is not None:
        params["actor"] = actor
    if since is not None:
        params["since"] = since
    if until is not None:
        params["until"] = until
    return await knowledge_proxy.get_knowledge_changelog(user, project_id, params)


@app.get("/api/v2/projects/{project_id}/knowledge/profile")
async def get_project_knowledge_profile(
    project_id: str,
    user: CurrentUser,
):
    """获取项目知识画像（ProjectProfile 节点，代理 knowledge-service）。"""
    profile = await knowledge_proxy.get_knowledge_profile(user, project_id)
    return {"project_id": project_id, "profile": profile}


@app.put("/api/v2/projects/{project_id}/knowledge/profile")
async def put_project_knowledge_profile(
    project_id: str,
    body: dict,
    user: CurrentUser,
):
    """提交项目知识画像候选（走 knowledge-service 审批/治理规则）。"""
    return await knowledge_proxy.put_knowledge_profile(user, project_id, body)


@app.get("/api/v2/projects/{project_id}/knowledge/pending")
async def get_knowledge_pending(
    project_id: str,
    user: CurrentUser,
    batch_type: str | None = Query(default=None, description="按批次类型过滤"),
    limit: int = Query(default=50, ge=1, le=200, description="返回条数上限"),
    offset: int = Query(default=0, ge=0, description="偏移量"),
):
    """查询待审知识候选队列（含冲突摘要/重复标记/队列汇总）。"""
    return await knowledge_proxy.list_pending_batches(
        user,
        project_id,
        batch_type=batch_type,
        limit=limit,
        offset=offset,
    )


@app.get("/api/v2/projects/{project_id}/knowledge/batches/{batch_id}")
async def get_knowledge_batch(
    project_id: str,
    batch_id: str,
    user: CurrentUser,
):
    """查询单个审批批次详情（含 conflict snapshot 与 items）。"""
    return await knowledge_proxy.get_batch_detail(user, project_id, batch_id)


@app.post("/api/v2/projects/{project_id}/knowledge/batches/{batch_id}/approve")
async def approve_knowledge_batch(
    project_id: str,
    batch_id: str,
    req: KnowledgeBatchApproveRequest,
    user: CurrentUser,
):
    """审批通过批次（写入知识节点/图并记录审计）。"""
    return await knowledge_proxy.approve_batch(
        user, project_id, batch_id, review_comment=req.review_comment
    )


@app.post("/api/v2/projects/{project_id}/knowledge/batches/{batch_id}/reject")
async def reject_knowledge_batch(
    project_id: str,
    batch_id: str,
    req: KnowledgeBatchRejectRequest,
    user: CurrentUser,
):
    """拒绝审批批次（必须填写拒绝原因）。"""
    return await knowledge_proxy.reject_batch(
        user, project_id, batch_id, review_comment=req.review_comment
    )


@app.post("/api/v2/projects/{project_id}/knowledge/batches/process")
async def process_knowledge_batches(
    project_id: str,
    req: KnowledgeBatchProcessRequest,
    user: CurrentUser,
):
    """批量审批（approve/reject/auto），支持 batch_ids 或 submission_id。"""
    return await knowledge_proxy.process_batches(
        user, project_id, req.model_dump(exclude_none=True)
    )


@app.get("/api/v2/projects/{project_id}/cognition/audit")
async def get_cognition_audit(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """项目认知质量审计与数据就绪检查（复用现有统计与计数）。"""
    from services.api.cognition_audit import build_cognition_audit

    authz.require_project_access(user, project_id, action="查看认知质量审计")
    try:
        return await build_cognition_audit(session, user, project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc


@app.post("/api/v2/projects/{project_id}/governance/recompute")
async def recompute_project_governance(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
    dry_run: bool = Query(default=False),
    limit: int = Query(default=500, ge=1, le=2000),
):
    """触发项目知识治理属性重算（管理员/项目管理者）。"""
    authz.require_project_access(user, project_id, manage=True, action="治理属性重算")
    result = await knowledge_proxy.recompute_governance(
        user, project_id, dry_run=dry_run, limit=limit
    )
    from uuid import UUID

    from reqradar.cognition.tasks import write_operation_audit

    try:
        pid = UUID(project_id)
    except ValueError:
        pid = None
    if pid is not None and not dry_run:
        await write_operation_audit(
            session,
            project_id=pid,
            actor=str(user.get("user_id") or user.get("username") or "unknown"),
            action="recompute_governance",
            target_type="project",
            target_id=project_id,
            detail={"checked": result.get("checked"), "changed": result.get("changed")},
        )
        await session.commit()
    return result


@app.post("/api/v2/projects/{project_id}/knowledge/{kid}/verify")
async def verify_knowledge(
    project_id: str,
    kid: str,
    req: KnowledgeVerifyRequest,
    user: CurrentUser,
):
    """人工验证知识节点：提升置信度并刷新 last_verified_at。"""
    authz.require_project_access(user, project_id, manage=True, action="验证知识")
    return await knowledge_proxy.verify_knowledge(user, project_id, kid, {"note": req.note})


@app.get("/api/v2/projects/{project_id}/code/modules")
async def list_project_code_modules(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
    path_prefix: str | None = Query(default=None, description="仓库相对路径前缀"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    """查询项目代码模块列表（只读聚合，支持路径前缀过滤）。"""
    from uuid import UUID

    authz.require_project_access(user, project_id, action="查看代码模块")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    return await code_links.list_code_modules(
        session, pid, path_prefix=path_prefix, limit=limit, offset=offset
    )


@app.get("/api/v2/projects/{project_id}/modules/{node_id}/code")
async def get_project_module_code(
    project_id: str,
    node_id: str,
    session: DBSession,
    user: CurrentUser,
    limit: int = Query(default=200, ge=1, le=500),
):
    """查看业务 ModuleProfile 关联的代码模块与依赖边摘要。"""
    from uuid import UUID

    authz.require_project_access(user, project_id, action="查看模块代码")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    entry = await knowledge_proxy.get_knowledge_detail(user, project_id, node_id)
    if entry.get("node_type") != "ModuleProfile":
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "MODULE_NOT_FOUND", "message": "模块不存在"}},
        )
    module_node = {
        "node_id": entry.get("knowledge_id"),
        "source": entry.get("source") or {},
        "properties": entry.get("properties") or {},
    }
    return await code_links.module_code_view(session, pid, module_node, limit=limit)


@app.get("/api/v2/projects/{project_id}/knowledge/nodes/{node_id}/revisions")
async def get_knowledge_node_revisions(
    project_id: str,
    node_id: str,
    user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """查询知识节点历史版本列表（代理 knowledge-service）。"""
    return await knowledge_proxy.list_node_revisions(
        user, project_id, node_id, limit=limit, offset=offset
    )


@app.get("/api/v2/projects/{project_id}/knowledge/nodes/{node_id}/revisions/{version}")
async def get_knowledge_node_revision(
    project_id: str,
    node_id: str,
    version: int,
    user: CurrentUser,
):
    """查询知识节点指定历史版本完整快照（代理 knowledge-service）。"""
    return await knowledge_proxy.get_node_revision(user, project_id, node_id, version)


@app.post("/api/v2/projects/{project_id}/knowledge/nodes/{node_id}/restore")
async def restore_knowledge_node(
    project_id: str,
    node_id: str,
    req: KnowledgeRestoreRequest,
    user: CurrentUser,
):
    """恢复知识节点到指定历史版本（生成新版本，不改变状态）。"""
    authz.require_project_access(user, project_id, manage=True, action="恢复知识版本")
    return await knowledge_proxy.restore_node_revision(
        user, project_id, node_id, version=req.version, operation_id=req.operation_id
    )


async def _enrich_code_ref_revisions(
    session: AsyncSession, project_id: str, body: dict
) -> None:
    """为缺少 repo_revision 的 code_ref 注入项目当前索引 revision，闭环 freshness。"""
    try:
        source = body.get("source")
        if not isinstance(source, dict):
            return
        refs: list[Any] = []
        if isinstance(source.get("code_ref"), dict):
            refs.append(source["code_ref"])
        if isinstance(source.get("code_refs"), list):
            refs.extend(ref for ref in source["code_refs"] if isinstance(ref, dict))
        if not refs:
            return
        from uuid import UUID

        from reqradar.kernel.models import Project, ProjectSource

        pid = UUID(project_id)
        project = (
            await session.execute(select(Project).where(Project.id == pid))
        ).scalar_one_or_none()
        revision = getattr(project, "indexed_revision", None) if project is not None else None
        if not revision and project is not None and isinstance(project.profile_data, dict):
            scan_meta = project.profile_data.get("scan_meta")
            if isinstance(scan_meta, dict):
                revision = scan_meta.get("source_revision")
        try:
            source_rows = list(
                (
                    await session.execute(
                        select(ProjectSource).where(
                            ProjectSource.project_id == pid,
                            ProjectSource.is_active.is_(True),
                        )
                    )
                )
                .scalars()
                .all()
            )
        except Exception:  # noqa: BLE001 - 兼容旧/降级会话，回退单源
            source_rows = []
        source_by_id = {
            f"repo:{project_id}:{src.source_key}": src for src in source_rows
        }
        legacy_source_id = f"repo:{project_id}"
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            original_source_id = str(ref.get("source_id") or "")
            source_id = original_source_id
            file_path = str(ref.get("file_path") or "").lstrip("/")
            remapped = False
            if not source_id or source_id == legacy_source_id:
                matched = next(
                    (
                        src
                        for src in source_rows
                        if file_path == src.source_key or file_path.startswith(src.source_key + "/")
                    ),
                    None,
                )
                if matched is not None:
                    source_id = f"repo:{project_id}:{matched.source_key}"
                    remapped = source_id != original_source_id
                elif not source_id:
                    source_id = legacy_source_id
                ref["source_id"] = source_id
            src = source_by_id.get(source_id)
            recorded_revision = str(ref.get("repo_revision") or "")
            if remapped and recorded_revision and revision and recorded_revision == str(revision):
                ref.pop("repo_revision", None)
                recorded_revision = ""
            if not recorded_revision:
                if src is not None:
                    commit = src.last_indexed_commit
                    if commit:
                        ref["repo_revision"] = str(commit)
                elif revision and source_id == legacy_source_id:
                    ref["repo_revision"] = str(revision)
    except Exception as exc:  # noqa: BLE001 - 补全失败降级，不阻断候选提交
        logger.debug("enrich code_ref revision skipped: project=%s error=%s", project_id, exc)


@app.post("/api/v2/projects/{project_id}/knowledge/nodes")
async def create_knowledge_node(
    project_id: str,
    req: KnowledgeNodeCreateRequest,
    session: DBSession,
    user: CurrentUser,
):
    """提交新建知识节点候选（业务 ModuleProfile 等，dev 可提交）。"""
    authz.require_project_access(user, project_id, write=True, action="创建知识节点")
    body = req.model_dump(exclude_none=True)
    await _enrich_code_ref_revisions(session, project_id, body)
    return await knowledge_proxy.submit_node_create(
        user,
        project_id,
        body,
        operation_id=req.operation_id,
    )


@app.post("/api/v2/projects/{project_id}/knowledge/edges", status_code=201)
async def create_knowledge_edge(
    project_id: str,
    req: KnowledgeEdgeCreateRequest,
    user: CurrentUser,
):
    """提交知识关系候选（edge+create，进入审批流）。"""
    authz.require_project_access(user, project_id, write=True, action="创建知识关系")
    return await knowledge_proxy.submit_edge_create(
        user, project_id, req.model_dump(exclude_none=True), operation_id=req.operation_id
    )


@app.post("/api/v2/projects/{project_id}/knowledge/nodes/{node_id}/revalidate")
async def revalidate_knowledge_node(
    project_id: str,
    node_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """复核 stale 节点：仅返回代码版本差异提示，不自动改内容。"""
    from uuid import UUID

    from reqradar.kernel.models import Project, ProjectSource

    authz.require_project_access(user, project_id, action="复核知识节点")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    project = (
        await session.execute(select(Project).where(Project.id == pid))
    ).scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")
    entry = await knowledge_proxy.get_knowledge_detail(user, project_id, node_id)
    legacy_revision = project.indexed_revision
    scan_meta = {}
    if isinstance(project.profile_data, dict) and isinstance(
        project.profile_data.get("scan_meta"), dict
    ):
        scan_meta = project.profile_data["scan_meta"]
    if not legacy_revision and scan_meta.get("source_revision"):
        legacy_revision = str(scan_meta["source_revision"])
    try:
        source_rows = list(
            (
                await session.execute(
                    select(ProjectSource).where(
                        ProjectSource.project_id == pid,
                        ProjectSource.is_active.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
    except Exception:  # noqa: BLE001 - 兼容旧/降级会话，回退单源
        source_rows = []
    revisions_by_source: dict[str, str] = {}
    for src in source_rows:
        rev = src.last_indexed_commit or src.pinned_commit
        if rev:
            revisions_by_source[f"repo:{project_id}:{src.source_key}"] = str(rev)
    if legacy_revision:
        revisions_by_source.setdefault(f"repo:{project_id}", str(legacy_revision))
    source = entry.get("source") if isinstance(entry.get("source"), dict) else {}
    refs: list[dict] = []
    if isinstance(source.get("code_ref"), dict):
        refs.append(source["code_ref"])
    if isinstance(source.get("code_refs"), list):
        refs.extend(r for r in source["code_refs"] if isinstance(r, dict))
    diffs: list[dict] = []
    for ref in refs:
        recorded = ref.get("repo_revision")
        source_id = str(ref.get("source_id") or "")
        if not source_id:
            source_id = f"repo:{project_id}"
        current_revision = revisions_by_source.get(source_id)
        if not recorded or not current_revision:
            continue
        if str(recorded) != str(current_revision):
            diffs.append(
                {
                    "source_id": source_id,
                    "file_path": ref.get("file_path"),
                    "recorded_revision": str(recorded),
                    "current_revision": str(current_revision),
                }
            )
    return {
        "project_id": project_id,
        "node_id": node_id,
        "current_revision": legacy_revision or (
            next(iter(revisions_by_source.values()), None) if len(revisions_by_source) == 1 else None
        ),
        "source_revisions": revisions_by_source,
        "stale": bool(diffs),
        "diffs": diffs,
        "message": (
            "节点引用的代码版本已变化，请人工确认后验证或提交修正（不会自动覆盖内容）"
            if diffs
            else "未发现代码版本差异"
        ),
    }


@app.put("/api/v2/projects/{project_id}/knowledge/nodes/{node_id}")
async def update_knowledge_node(
    project_id: str,
    node_id: str,
    req: KnowledgeNodeUpdateRequest,
    session: DBSession,
    user: CurrentUser,
):
    """提交知识节点更新候选（ModuleProfile 等，dev 可提交，需审批/版本保护）。"""
    authz.require_project_access(user, project_id, write=True, action="更新知识节点")
    patch = req.model_dump(exclude_none=True)
    operation_id = patch.pop("operation_id", None)
    await _enrich_code_ref_revisions(session, project_id, patch)
    return await knowledge_proxy.submit_node_update(
        user, project_id, node_id, patch, operation_id=operation_id
    )


@app.get("/api/v2/projects/{project_id}/knowledge/{kid}")
async def get_knowledge_detail(
    project_id: str,
    kid: str,
    user: CurrentUser,
    knowledge_type: str | None = Query(default=None, description="知识类型（兼容参数）"),
):
    """查询单条知识详情（代理 knowledge-service）。"""
    return await knowledge_proxy.get_knowledge_detail(user, project_id, kid)


@app.put("/api/v2/projects/{project_id}/knowledge/{kid}")
async def update_knowledge(
    project_id: str,
    kid: str,
    req: KnowledgeUpdateRequest,
    user: CurrentUser,
):
    """提交知识更新候选（经 knowledge-service 待审队列）。"""
    return await knowledge_proxy.update_knowledge(
        user, project_id, kid, req.model_dump(exclude_none=True)
    )


@app.post("/api/v2/projects/{project_id}/knowledge/{kid}/deprecate")
async def deprecate_knowledge(
    project_id: str,
    kid: str,
    req: DeprecateKnowledgeRequest,
    user: CurrentUser,
):
    """废弃/归档知识节点（软删除 + 审计，代理 knowledge-service）。"""
    return await knowledge_proxy.deprecate_knowledge(
        user, project_id, kid, req.model_dump(exclude_none=True)
    )


@app.get("/api/v2/knowledge/recent")
async def get_recent_knowledge(
    session: DBSession,
    user: CurrentUser,
    limit: int = Query(default=4, ge=1, le=50, description="返回条数上限"),
):
    """查询最近更新的知识（Dashboard 用，代理 knowledge-service）。"""
    project_ids = await _accessible_active_project_ids(session, user)
    return await knowledge_proxy.recent_knowledge(user, limit=limit, project_scope=project_ids)


@app.get("/api/v2/knowledge/topics")
async def get_knowledge_topics(
    session: DBSession,
    user: CurrentUser,
    limit: int = Query(default=10, ge=1, le=50, description="返回条数上限"),
):
    """查询热门知识领域（Dashboard 用，代理 knowledge-service）。"""
    project_ids = await _accessible_active_project_ids(session, user)
    return await knowledge_proxy.knowledge_topics(user, limit=limit, project_scope=project_ids)


# ---------------------------------------------------------------------------
# Knowledge Outbox 运维路由（人工重投 / 过期清理 / 统计；仅管理员）
# ---------------------------------------------------------------------------


def _require_admin_user(user: dict) -> None:
    if not (user.get("is_superuser") or str(user.get("role") or "").lower() == "admin"):
        raise HTTPException(
            status_code=403,
            detail={"error": {"code": "FORBIDDEN", "message": "仅管理员可执行该操作"}},
        )


@app.get("/api/v2/knowledge/outbox")
async def list_knowledge_outbox(
    session: DBSession,
    user: CurrentUser,
    status: str | None = Query(default=None, description="按状态过滤"),
    project_id: str | None = Query(default=None, description="按项目过滤"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """知识沉淀 outbox 列表（仅管理员；用于 dead_letter 人工重投定位）。"""
    _require_admin_user(user)
    from uuid import UUID

    from reqradar.kernel.models import KnowledgeOutbox

    allowed = {"pending", "processing", "delivered", "dead_letter"}
    if status and status not in allowed:
        raise HTTPException(status_code=400, detail="非法 outbox 状态")
    clauses = []
    if status:
        clauses.append(KnowledgeOutbox.status == status)
    if project_id:
        try:
            clauses.append(KnowledgeOutbox.project_id == UUID(project_id))
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    total = int(
        (
            await session.execute(select(func.count()).select_from(KnowledgeOutbox).where(*clauses))
        ).scalar_one()
    )
    rows = (
        (
            await session.execute(
                select(KnowledgeOutbox)
                .where(*clauses)
                .order_by(KnowledgeOutbox.created_at.desc(), KnowledgeOutbox.id.asc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    items = [
        {
            "id": str(row.id),
            "project_id": str(row.project_id),
            "session_id": str(row.session_id) if row.session_id else None,
            "operation_id": row.operation_id,
            "status": row.status,
            "retry_count": row.retry_count,
            "max_retries": row.max_retries,
            "last_error": row.last_error,
            "next_retry_at": row.next_retry_at.isoformat() if row.next_retry_at else None,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
        for row in rows
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@app.get("/api/v2/knowledge/outbox/stats")
async def get_knowledge_outbox_stats(
    session: DBSession,
    user: CurrentUser,
    project_id: str | None = Query(default=None, description="按项目过滤"),
):
    """知识沉淀 outbox 状态统计（dead_letter 告警运维用）。"""
    _require_admin_user(user)
    from uuid import UUID

    from reqradar.infrastructure.knowledge_outbox import outbox_stats

    pid = None
    if project_id:
        try:
            pid = UUID(project_id)
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    return {"stats": await outbox_stats(session, project_id=pid)}


@app.post("/api/v2/knowledge/outbox/{outbox_id}/requeue")
async def requeue_knowledge_outbox(
    outbox_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """人工重投 dead_letter outbox 任务。"""
    _require_admin_user(user)
    from uuid import UUID

    from reqradar.infrastructure.knowledge_outbox import requeue_dead_letter

    try:
        oid = UUID(outbox_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的 outbox_id") from exc
    try:
        item = await requeue_dead_letter(session, oid)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="outbox 记录不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "id": str(item.id),
        "operation_id": item.operation_id,
        "status": item.status,
        "retry_count": item.retry_count,
        "next_retry_at": item.next_retry_at.isoformat() if item.next_retry_at else None,
    }


@app.post("/api/v2/knowledge/outbox/cleanup")
async def cleanup_knowledge_outbox(
    session: DBSession,
    user: CurrentUser,
):
    """清理过期 outbox 任务（过期未完成转 dead_letter，过期终态删除）。"""
    _require_admin_user(user)
    from reqradar.infrastructure.knowledge_outbox import cleanup_expired_outbox

    return await cleanup_expired_outbox(session)


# ---------------------------------------------------------------------------
# Graph 路由（C-04 §4.6；长期知识图谱统一走 knowledge-service 通用图查询）
# ---------------------------------------------------------------------------


@app.get("/api/v2/projects/{project_id}/graph")
async def get_graph_overview(
    project_id: str,
    user: CurrentUser,
    node_types: str | None = Query(default=None, description="节点类型（逗号分隔）"),
    types: str | None = Query(default=None, description="节点类型别名（逗号分隔）"),
    status: str = Query(default="approved", description="状态: approved/archived/all"),
    freshness: str | None = Query(default=None, description="新鲜度过滤"),
    q: str | None = Query(default=None, description="标题/需求主键关键词"),
    limit: int = Query(default=300, ge=1, le=1000, description="节点数上限"),
    offset: int = Query(default=0, ge=0, description="偏移量"),
):
    """查询项目知识图谱节点页（节点 + 内部关系边 + 分页）。"""
    return await knowledge_proxy.graph_overview(
        user,
        project_id,
        node_types=node_types or types,
        status=status,
        freshness=freshness,
        q=q,
        limit=limit,
        offset=offset,
    )


@app.get("/api/v2/projects/{project_id}/graph/explorer")
async def get_graph_explorer(
    project_id: str,
    user: CurrentUser,
    status: str = Query(default="all", description="状态: approved/archived/all"),
    limit: int = Query(default=5000, ge=1, le=5000, description="节点保护上限"),
):
    """查询 Knowledge Graph Explorer 全量轻量图快照（节点 + 全部真实关系边）。"""
    return await knowledge_proxy.graph_explorer(user, project_id, status=status, limit=limit)


@app.get("/api/v2/projects/{project_id}/graph/tree")
async def get_graph_tree(
    project_id: str,
    user: CurrentUser,
    status: str = Query(default="approved", description="状态: approved/archived/all"),
    q: str | None = Query(default=None, description="需求标题/主键关键词"),
    limit: int = Query(default=100, ge=1, le=200, description="需求条数上限"),
    offset: int = Query(default=0, ge=0, description="偏移量"),
):
    """查询需求中心关系树（Requirement + 一跳关联资产与关系边）。"""
    return await knowledge_proxy.graph_tree(
        user, project_id, status=status, q=q, limit=limit, offset=offset
    )


@app.get("/api/v2/projects/{project_id}/graph/neighbors")
async def get_graph_neighbors(
    project_id: str,
    user: CurrentUser,
    node_id: str = Query(description="知识节点 ID"),
    node_type: str | None = Query(default=None, description="节点类型（兼容参数）"),
    relation_type: str | None = Query(default=None, description="关系类型过滤"),
    edge_type: str | None = Query(default=None, description="边类型过滤（新契约）"),
    direction: str = Query(default="both", description="遍历方向（兼容参数）"),
    depth: int = Query(default=1, description="遍历深度"),
    limit: int = Query(default=50, description="返回条数上限"),
):
    """查询知识节点邻居（代理 knowledge-service 通用图查询）。"""
    return await knowledge_proxy.graph_neighbors(
        user,
        project_id,
        node_id=node_id,
        edge_type=edge_type or relation_type,
        depth=depth,
        limit=limit,
    )


@app.get("/api/v2/projects/{project_id}/graph/path")
async def get_graph_path(
    project_id: str,
    user: CurrentUser,
    from_id: str | None = Query(default=None, description="起点节点 ID"),
    source_id: str | None = Query(default=None, description="起点节点 ID（兼容别名）"),
    to_id: str | None = Query(default=None, description="终点节点 ID"),
    target_id: str | None = Query(default=None, description="终点节点 ID（兼容别名）"),
    from_type: str | None = Query(default=None, description="起点类型（兼容参数）"),
    to_type: str | None = Query(default=None, description="终点类型（兼容参数）"),
    edge_type: str | None = Query(default=None, description="边类型过滤"),
    max_depth: int = Query(default=5, description="最大搜索深度"),
    limit: int = Query(default=5, ge=1, le=20, description="路径数量上限"),
):
    """查询知识图谱两节点间路径（代理 knowledge-service）。"""
    effective_from = from_id or source_id
    effective_to = to_id or target_id
    if not effective_from or not effective_to:
        raise HTTPException(status_code=422, detail="from_id/source_id 与 to_id/target_id 必填")
    return await knowledge_proxy.graph_path(
        user,
        project_id,
        from_id=effective_from,
        to_id=effective_to,
        max_depth=max_depth,
        limit=limit,
        edge_type=edge_type,
    )


@app.get("/api/v2/projects/{project_id}/graph/subgraph")
async def get_graph_subgraph(
    project_id: str,
    user: CurrentUser,
    node_id: str = Query(description="中心知识节点 ID"),
    depth: int = Query(default=2, ge=1, le=5, description="子图深度"),
    max_nodes: int = Query(default=200, ge=1, le=1000, description="最大节点数"),
):
    """查询知识图谱子图（代理 knowledge-service）。"""
    return await knowledge_proxy.graph_subgraph(
        user, project_id, node_id=node_id, depth=depth, max_nodes=max_nodes
    )


# ── Entity Links ──────────────────────────────────────────────


@app.post("/api/v2/projects/{project_id}/links", status_code=410)
async def create_entity_link(
    project_id: str,
    data: dict,
    user: CurrentUser,
):
    """旧实体链接写入接口已移除（长期知识关系请走 knowledge-service 通用图/提交 API）。"""
    raise HTTPException(
        status_code=410,
        detail={
            "error": {
                "code": "LEGACY_LINKS_API_REMOVED",
                "message": "实体链接旧接口已移除，请使用 /api/v2/projects/{project_id}/graph/* 或 knowledge-service 内部 API",
            }
        },
    )


@app.get("/api/v2/projects/{project_id}/links")
async def query_entity_links(
    project_id: str,
    user: CurrentUser,
):
    """旧实体链接查询接口已移除。"""
    raise HTTPException(
        status_code=410,
        detail={
            "error": {
                "code": "LEGACY_LINKS_API_REMOVED",
                "message": "实体链接旧接口已移除，请使用 /api/v2/projects/{project_id}/graph/* 查询知识图谱",
            }
        },
    )


@app.get("/api/v2/graph/knowledge/neighbors")
async def get_knowledge_neighbors(
    project_id: str,
    user: CurrentUser,
    node_id: str = Query(description="知识节点 ID"),
    depth: int = Query(default=1, description="遍历深度"),
    limit: int = Query(default=50, description="返回条数上限"),
):
    """查询知识节点邻域（兼容旧路径，代理 knowledge-service 通用图查询）。"""
    return await knowledge_proxy.graph_neighbors(
        user, project_id, node_id=node_id, depth=depth, limit=limit
    )


# ---------------------------------------------------------------------------
# Trace 路由（C-04 §4.7）
# ---------------------------------------------------------------------------


@app.get("/api/v2/sessions/{session_id}/trace")
async def get_trace(
    session_id: str,
    request: Request,
    user: CurrentUser,
    step_start: int | None = Query(default=None, description="起始步骤"),
    step_end: int | None = Query(default=None, description="结束步骤"),
    include_cognitive: bool = Query(default=True, description="是否包含 Cognitive 级事件"),
    include_context: bool = Query(default=False, description="是否包含 Context Pipeline 事件"),
):
    """查询推理链 Trace。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, session_id, jwt)
    params: dict = {
        "include_cognitive": include_cognitive,
        "include_context": include_context,
    }
    if step_start is not None:
        params["step_start"] = step_start
    if step_end is not None:
        params["step_end"] = step_end
    try:
        return await service_client.get_trace(session_id, params, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


# ---------------------------------------------------------------------------
# Report 路由
# ---------------------------------------------------------------------------


@app.post("/api/v2/reports/generate", status_code=202)
async def generate_report(
    req: GenerateReportRequest,
    request: Request,
    user: CurrentUser,
):
    """请求生成报告。"""
    jwt = _extract_jwt(request)
    await _authorize_session(user, req.session_id, jwt, write=True)
    try:
        return await service_client.generate_report(
            req.session_id, req.template_id, req.output_format, jwt
        )
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/reports/{task_id}/status")
async def get_report_status(
    task_id: str,
    request: Request,
    session: DBSession,
    user: CurrentUser,
):
    """查询报告生成状态。"""
    jwt = _extract_jwt(request)
    await _authorize_report_task(session, user, task_id)
    try:
        return await service_client.get_report_status(task_id, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/reports/{task_id}/content")
async def get_report_content(
    task_id: str,
    request: Request,
    session: DBSession,
    user: CurrentUser,
):
    """获取报告正文。"""
    jwt = _extract_jwt(request)
    await _authorize_report_task(session, user, task_id)
    try:
        return await service_client.get_report_content(task_id, jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


# ---------------------------------------------------------------------------
# Project CRUD 路由（直连 PG）
# ---------------------------------------------------------------------------


@app.post("/api/v2/projects", status_code=201)
async def create_project(
    req: CreateProjectRequest,
    session: DBSession,
    user: CurrentUser,
):
    """创建项目 — 按 source_type 分流到不同创建场景。

    四种场景：
      - empty: 纯记录创建
      - git:   git clone 到 data/projects/{id}/source/
      - local: 复用本地现有目录
      - upload: 接收 zip/tar 压缩包并解压
    ingestion 不可用时降级为 status=ready，跳过索引。
    """
    from uuid import uuid4

    from reqradar.kernel.models import Project, ProjectSource

    project_id = uuid4()
    if req.source_type in {"git", "local"} and not authz.is_admin_user(user):
        raise HTTPException(
            status_code=403,
            detail={"error": {"code": "FORBIDDEN", "message": "仅管理员可创建外部来源项目"}},
        )
    # 从环境变量派生绝对路径，避免依赖 cwd；与 ingestion-service 共享 project-data 卷
    data_dir = Path(os.environ.get("PROJECT_DATA_DIR", "/app/data")) / "projects" / str(project_id)
    source_path: str | None = None

    # ── 场景分流 ──
    if req.source_type == "git":
        source_path = await _create_from_git(data_dir, req.source_config or {})
    elif req.source_type == "local":
        source_path = _create_from_local(data_dir, req.source_config or {})
    elif req.source_type == "upload":
        # upload 场景需要 UploadFile，由单独的端点处理
        raise HTTPException(
            status_code=400,
            detail="上传场景请使用 multipart/form-data 端点: POST /api/v2/projects/upload",
        )
    # else: empty — 纯记录

    project = Project(
        id=project_id,
        name=req.name,
        description=req.description or "",
        source_type=req.source_type,
        source_config=req.source_config or {},
        repo_path=source_path,
        owner_id=user.get("user_id") if user else None,
        status="creating",  # 初始状态，场景完成后更新为 ready
    )
    session.add(project)
    await session.flush()
    if source_path:
        session.add(
            ProjectSource(
                project_id=project_id,
                source_key=_DEFAULT_PROJECT_SOURCE_KEY,
                source_type=req.source_type,
                location=source_path,
                is_active=True,
                index_git=True,
            )
        )
    await _add_project_owner_member(session, project_id, user)
    await session.commit()

    # 场景完成后更新状态
    project.status = "ready"
    await session.commit()
    await session.refresh(project)
    return _project_to_response(project)


async def _add_project_owner_member(session: AsyncSession, project_id, user: dict) -> None:
    """创建项目时把创建者写入 project_members（role=owner）。"""
    from uuid import UUID

    from reqradar.kernel.models import ProjectMember

    try:
        uid = UUID(str(user.get("user_id") or ""))
    except (ValueError, TypeError):
        return
    session.add(
        ProjectMember(
            project_id=project_id,
            user_id=uid,
            role="owner",
        )
    )


@app.post("/api/v2/projects/upload", status_code=201)
async def create_project_upload(
    session: DBSession,
    user: CurrentUser,
    name: str = Form(description="项目名称"),
    description: str = Form(default="", description="项目描述"),
    file: UploadFile | None = None,
):
    """上传压缩包创建项目（multipart/form-data）。"""
    from pathlib import Path
    from uuid import uuid4

    from reqradar.kernel.models import Project, ProjectSource

    if not authz.is_admin_user(user):
        raise HTTPException(
            status_code=403,
            detail={"error": {"code": "FORBIDDEN", "message": "仅管理员可上传压缩包创建项目"}},
        )
    if file is None:
        raise HTTPException(status_code=400, detail="请上传压缩包文件")

    safe_name = _sanitize_upload_filename(file.filename or "archive.zip")
    project_id = uuid4()
    data_dir = Path(os.environ.get("PROJECT_DATA_DIR", "/app/data")) / "projects" / str(project_id)

    source_path = await _create_from_upload(data_dir, file)
    file.filename = safe_name

    project = Project(
        id=project_id,
        name=name,
        description=description,
        source_type="upload",
        source_config={"original_filename": safe_name},
        repo_path=source_path,
        owner_id=user.get("user_id") if user else None,
        status="creating",
    )
    session.add(project)
    await session.flush()
    session.add(
        ProjectSource(
            project_id=project_id,
            source_key=_DEFAULT_PROJECT_SOURCE_KEY,
            source_type="upload",
            location=source_path,
            is_active=True,
            index_git=True,
        )
    )
    await _add_project_owner_member(session, project_id, user)
    await session.commit()

    # 解压完成后更新状态
    project.status = "ready"
    await session.commit()
    await session.refresh(project)
    return _project_to_response(project)


# ── 创建场景辅助函数 ──

_ARCHIVE_MAX_BYTES = 50 * 1024 * 1024
_ARCHIVE_MAX_EXTRACTED_BYTES = 500 * 1024 * 1024
_ARCHIVE_MAX_FILES = 10000


def _sanitize_upload_filename(filename: str | None) -> str:
    """只保留 basename，拒绝路径分隔符/空字节/相对目录片段，防止路径穿越。"""
    raw = str(filename or "").replace("\\", "/").replace("\x00", "")
    name = raw.rsplit("/", 1)[-1].strip()
    if not name or name in {".", ".."}:
        return "document"
    if len(name) > 200:
        stem, dot, suffix = name.rpartition(".")
        if dot and len(suffix) <= 16:
            name = stem[: 200 - len(suffix) - 1] + "." + suffix
        else:
            name = name[:200]
    return name


def _local_source_roots() -> list[Path]:
    raw = (
        os.environ.get("LOCAL_SOURCE_ROOTS") or os.environ.get("PROJECT_LOCAL_SOURCE_ROOT") or ""
    ).strip()
    if raw:
        return [Path(item.strip()).resolve() for item in raw.split(",") if item.strip()]
    data_dir = Path(os.environ.get("PROJECT_DATA_DIR", "/app/data"))
    return [(data_dir / "imports").resolve()]


_blocked_host = blocked_host


async def _validate_remote_url(url: str, *, label: str = "URL") -> str:
    """校验外呼 URL：仅允许 http/https 公网目标，阻断内网/回环/链路本地/凭据注入。"""
    try:
        return await asyncio.to_thread(validate_public_url, url, label=label)
    except UnsafeUrlError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def _validate_project_source_location(
    source_type: str, location: str, project_id: str | None = None
) -> str:
    from reqradar.ingestion.sources import SourceAccessError, validate_source_location

    try:
        validated = await asyncio.to_thread(validate_source_location, source_type, location)
    except SourceAccessError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if "://" not in validated:
        data_root = Path(os.environ.get("PROJECT_DATA_DIR", "/app/data")).expanduser().resolve()
        resolved = Path(validated).expanduser().resolve()
        if resolved.is_relative_to(data_root):
            if resolved == data_root:
                raise HTTPException(status_code=400, detail="数据源路径不能是数据根目录本身")
            if project_id:
                own_root = (data_root / "projects" / str(project_id)).resolve()
                allowed_roots = _local_source_roots()
                in_own_project = resolved.is_relative_to(own_root)
                in_import_root = any(
                    resolved != root and resolved.is_relative_to(root)
                    for root in allowed_roots
                )
                if not in_own_project and not in_import_root:
                    raise HTTPException(
                        status_code=400,
                        detail="本地数据源路径仅允许项目自身目录或配置的导入根目录",
                    )
    return validated


def _validate_git_url(git_url: str) -> str:
    raw = str(git_url or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="source_config.git_url 为必填项")
    if raw.startswith("-") or raw.startswith("file://") or "::" in raw:
        raise HTTPException(status_code=400, detail="不支持该 git_url 格式")
    parts = urlsplit(raw)
    if parts.scheme not in {"http", "https"}:
        raise HTTPException(status_code=400, detail="git_url 仅支持 http/https 协议")
    allowed_env = os.environ.get("GIT_ALLOWED_HOSTS", "").strip()
    if allowed_env:
        allowed_hosts = {h.strip().lower() for h in allowed_env.split(",") if h.strip()}
        if (parts.hostname or "").lower() not in allowed_hosts:
            raise HTTPException(status_code=400, detail="git_url 主机不在允许列表中")
    return raw


async def _create_from_git(data_dir: Path, source_config: dict) -> str:
    """git clone 场景 — 校验 URL 后限时克隆仓库到本地并限制体积。"""
    import shutil

    git_url = _validate_git_url(str(source_config.get("git_url") or ""))
    branch = str(source_config.get("branch") or "").strip()
    await _validate_remote_url(git_url, label="git_url")
    if branch:
        import re

        if branch.startswith("-") or ".." in branch:
            raise HTTPException(status_code=400, detail="非法 branch 名称")
        if not re.match(r"^[A-Za-z0-9._/-]+$", branch):
            raise HTTPException(status_code=400, detail="非法 branch 名称")

    data_dir.mkdir(parents=True, exist_ok=True)
    dest = data_dir / "source"
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)

    cmd = ["git", "-c", "http.followRedirects=false", "clone"]
    if branch:
        cmd.extend(["-b", branch])
    cmd.extend(["--", git_url, str(dest)])
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ALLOW_PROTOCOL"] = "http:https"
    timeout = max(5.0, float(os.environ.get("GIT_CLONE_TIMEOUT_SECONDS", "120")))
    try:
        process = await asyncio.to_thread(
            lambda: subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                check=False,
            )
        )
    except subprocess.TimeoutExpired as exc:
        shutil.rmtree(dest, ignore_errors=True)
        raise HTTPException(status_code=400, detail=f"git clone 超时（>{timeout:.0f}s）") from exc
    except FileNotFoundError as exc:
        shutil.rmtree(dest, ignore_errors=True)
        raise HTTPException(
            status_code=503,
            detail="服务器缺少 git 可执行文件，无法克隆仓库，请联系管理员",
        ) from exc
    except OSError as exc:
        shutil.rmtree(dest, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"执行 git clone 失败: {exc}") from exc
    if process.returncode != 0:
        shutil.rmtree(dest, ignore_errors=True)
        raise HTTPException(
            status_code=400,
            detail=f"git clone 失败: {(process.stderr or process.stdout or '')[:1000]}",
        )
    max_bytes = int(os.environ.get("GIT_CLONE_MAX_BYTES", str(500 * 1024 * 1024)))
    total = 0
    for item in dest.rglob("*"):
        if item.is_file() and not item.is_symlink():
            total += item.stat().st_size
            if total > max_bytes:
                shutil.rmtree(dest, ignore_errors=True)
                raise HTTPException(status_code=400, detail="仓库体积超过限制")
    return str(dest)


def _create_from_local(data_dir: Path, source_config: dict) -> str:
    """本地目录场景 — 仅允许复制白名单根目录内的普通目录到共享卷。"""
    import os as _os
    import shutil

    local_path = str(source_config.get("local_path") or "").strip()
    if not local_path:
        raise HTTPException(status_code=400, detail="source_config.local_path 为必填项")
    path = Path(local_path).resolve()
    roots = _local_source_roots()
    if not any(path != root and path.is_relative_to(root) for root in roots):
        raise HTTPException(
            status_code=400,
            detail="local_path 不在允许的本地来源根目录内",
        )
    if not path.exists():
        raise HTTPException(status_code=400, detail=f"目录不存在: {local_path}")
    if not path.is_dir():
        raise HTTPException(status_code=400, detail=f"路径不是目录: {local_path}")

    # 校验可读性 + 拒绝符号链接（避免解引用复制根目录外的敏感文件）+ 大小/数量上限
    try:
        next(path.iterdir(), None)
    except PermissionError:
        raise HTTPException(status_code=400, detail=f"目录不可读: {local_path}") from None
    max_bytes = int(os.environ.get("LOCAL_SOURCE_MAX_BYTES", str(500 * 1024 * 1024)))
    file_count = 0
    total_bytes = 0
    for current_root, dirnames, filenames in _os.walk(path, followlinks=False):
        current = Path(current_root)
        for name in list(dirnames) + list(filenames):
            entry = current / name
            if entry.is_symlink():
                raise HTTPException(status_code=400, detail="本地来源目录不允许包含符号链接")
        for filename in filenames:
            entry = current / filename
            file_count += 1
            total_bytes += entry.stat().st_size
            if file_count > _ARCHIVE_MAX_FILES or total_bytes > max_bytes:
                raise HTTPException(status_code=400, detail="本地来源目录文件数或体积超过限制")

    data_dir.mkdir(parents=True, exist_ok=True)
    dest = data_dir / "source"
    shutil.copytree(path, dest, symlinks=False, dirs_exist_ok=True)
    return str(dest)


def _safe_archive_target(base: Path, raw_name: str) -> Path:
    """校验归档成员路径位于 base 内，返回目标绝对路径（拒绝绝对路径/../穿越）。"""
    from pathlib import PurePosixPath

    name = str(raw_name or "").replace("\\", "/").replace("\x00", "")
    if not name or name.startswith("/"):
        raise HTTPException(status_code=400, detail="压缩包包含非法路径")
    parts = [p for p in PurePosixPath(name).parts if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise HTTPException(status_code=400, detail="压缩包包含路径穿越成员")
    base_resolved = base.resolve()
    target = (base_resolved.joinpath(*parts)).resolve()
    try:
        target.relative_to(base_resolved)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="压缩包包含越界路径") from exc
    return target


async def _create_from_upload(data_dir: Path, file: UploadFile) -> str:
    """压缩包上传场景 — 解压 zip/tar.gz（安全成员校验 + 流式大小/数量限制）。"""
    import shutil

    content = await file.read(_ARCHIVE_MAX_BYTES + 1)
    if len(content) > _ARCHIVE_MAX_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"文件过大（上限 {_ARCHIVE_MAX_BYTES // (1024 * 1024)}MB）",
        )

    filename = _sanitize_upload_filename(file.filename or "archive.zip")
    data_dir.mkdir(parents=True, exist_ok=True)
    extract_dir = data_dir / "source"
    extract_dir.mkdir(exist_ok=True)
    try:
        await asyncio.to_thread(_extract_archive, content, filename, extract_dir)
    except Exception:
        shutil.rmtree(extract_dir, ignore_errors=True)
        raise
    return str(extract_dir)


def _extract_archive(content: bytes, filename: str, extract_dir: Path) -> None:
    """安全解压 zip/tar 归档：拒绝穿越/链接/设备文件，并在写入过程中限制数量与总量。"""
    import io
    import stat
    import tarfile
    import zipfile

    lower_name = filename.lower()
    max_files = _ARCHIVE_MAX_FILES
    max_bytes = _ARCHIVE_MAX_EXTRACTED_BYTES
    file_count = 0
    total_bytes = 0

    def _write_stream(target: Path, source) -> None:
        nonlocal file_count, total_bytes
        file_count += 1
        if file_count > max_files:
            raise HTTPException(status_code=400, detail=f"文件数过多（最大 {max_files}）")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as out:
            while True:
                chunk = source.read(64 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise HTTPException(
                        status_code=400,
                        detail=f"解压后过大（最大 {max_bytes} bytes）",
                    )
                out.write(chunk)

    if lower_name.endswith(".zip"):
        try:
            zf = zipfile.ZipFile(io.BytesIO(content))
        except zipfile.BadZipFile as exc:
            raise HTTPException(status_code=400, detail="无效的 zip 压缩包") from exc
        with zf:
            for info in zf.infolist():
                mode = (info.external_attr >> 16) & 0o170000
                if stat.S_ISLNK(mode):
                    raise HTTPException(status_code=400, detail="压缩包不允许包含符号链接")
                target = _safe_archive_target(extract_dir, info.filename)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if info.file_size and total_bytes + info.file_size > max_bytes:
                    raise HTTPException(status_code=400, detail="解压后过大")
                if file_count + 1 > max_files:
                    raise HTTPException(status_code=400, detail=f"文件数过多（最大 {max_files}）")
                with zf.open(info) as source:
                    _write_stream(target, source)
        return

    if lower_name.endswith((".tar.gz", ".tgz", ".tar")):
        mode = "r:gz" if lower_name.endswith((".tar.gz", ".tgz")) else "r:"
        try:
            tf = tarfile.open(fileobj=io.BytesIO(content), mode=mode)  # noqa: SIM115
        except tarfile.TarError as exc:
            raise HTTPException(status_code=400, detail="无效的 tar 压缩包") from exc
        with tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk():
                    raise HTTPException(status_code=400, detail="压缩包不允许包含链接成员")
                if not (member.isfile() or member.isdir()):
                    raise HTTPException(status_code=400, detail="压缩包包含不支持的成员类型")
                target = _safe_archive_target(extract_dir, member.name)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if member.size and total_bytes + member.size > max_bytes:
                    raise HTTPException(status_code=400, detail="解压后过大")
                source = tf.extractfile(member)
                if source is None:
                    raise HTTPException(status_code=400, detail="压缩包成员无法读取")
                with source:
                    _write_stream(target, source)
        return

    raise HTTPException(
        status_code=400,
        detail=f"不支持的压缩格式: {filename}（支持 .zip / .tar.gz / .tgz / .tar）",
    )


@app.get("/api/v2/projects")
async def list_projects(
    session: DBSession,
    user: CurrentUser,
    limit: int = Query(default=50, description="返回条数上限"),
    offset: int = Query(default=0, description="偏移量"),
    status: str | None = Query(default=None, description="按状态过滤"),
):
    """列出项目，附带批量统计信息（会话数/知识数/发布数）。

    用 3 次 GROUP BY 查询替代前端 N 次 stats 请求，避免 N+1 问题。
    """
    from reqradar.kernel.models import CognitiveSession, Project, RequirementRelease

    stmt = select(Project).where(Project.is_active == True)  # noqa: E712
    if status:
        stmt = stmt.where(Project.status == status)
    allowed = authz.allowed_project_ids(user)
    if allowed is not None:
        if not allowed:
            return ProjectListResponse(items=[], total=0, stats={})
        from uuid import UUID as _UUID

        allowed_uuids = []
        for pid in allowed:
            try:
                allowed_uuids.append(_UUID(pid))
            except ValueError:
                continue
        if not allowed_uuids:
            return ProjectListResponse(items=[], total=0, stats={})
        stmt = stmt.where(Project.id.in_(allowed_uuids))

    # 总数
    count_stmt = select(func.count()).select_from(stmt.subquery())
    total_result = await session.execute(count_stmt)
    total = total_result.scalar() or 0

    stmt = stmt.order_by(Project.created_at.desc()).offset(offset).limit(limit)
    result = await session.execute(stmt)
    projects = result.scalars().all()

    # 批量查询统计：3 次 GROUP BY，避免前端 N+1 请求
    project_ids = [p.id for p in projects]
    stats_map: dict[str, dict] = {}
    if project_ids:
        # 会话数
        session_rows = await session.execute(
            select(CognitiveSession.project_id, func.count())
            .where(CognitiveSession.project_id.in_(project_ids))
            .group_by(CognitiveSession.project_id)
        )
        session_counts = {row[0]: row[1] for row in session_rows}

        # 发布数
        release_rows = await session.execute(
            select(RequirementRelease.project_id, func.count())
            .where(RequirementRelease.project_id.in_(project_ids))
            .group_by(RequirementRelease.project_id)
        )
        release_counts = {row[0]: row[1] for row in release_rows}

        # 知识数：批量调用 knowledge-service 统计接口（不直接 COUNT 旧 L3 表）
        knowledge_stats = await knowledge_proxy.projects_knowledge_stats(
            user, [str(pid) for pid in project_ids]
        )
        for pid in project_ids:
            kstat = knowledge_stats.get(str(pid)) or {}
            stats_map[str(pid)] = {
                "session_count": session_counts.get(pid, 0),
                "knowledge_count": int(kstat.get("approved", kstat.get("total", 0))),
                "release_count": release_counts.get(pid, 0),
            }

    return ProjectListResponse(
        items=[_project_to_response(p) for p in projects],
        total=total,
        stats=stats_map,
    )


@app.get("/api/v2/search")
async def global_search(
    request: Request,
    session: DBSession,
    user: CurrentUser,
    q: str = Query(default="", description="全局搜索关键词"),
    limit: int = Query(default=20, ge=1, le=100, description="每类返回条数上限"),
    knowledge_types: str | None = Query(default=None, description="知识类型过滤（逗号分隔）"),
):
    """全局搜索：项目、分析会话与跨项目知识。

    知识部分按用户真实可访问项目逐个调用 knowledge-service /search 聚合；
    项目与会话由 BFF 从当前用户可访问范围读取，避免返回无权资源。
    """
    keyword = (q or "").strip()
    from uuid import UUID as _UUID

    from sqlalchemy import Text, cast, or_
    from sqlalchemy import func as sa_func

    from reqradar.kernel.models import CognitiveSession, Project

    if not keyword:
        return {
            "query": "",
            "projects": [],
            "sessions": [],
            "knowledge": [],
            "counts": {"projects": 0, "sessions": 0, "knowledge": 0},
        }

    search_started = time.perf_counter()
    project_ids = await _accessible_active_project_ids(session, user)
    phase_ms: dict[str, float] = {"scope": (time.perf_counter() - search_started) * 1000}
    project_uuid_ids: list[_UUID] = []
    for pid in project_ids:
        try:
            project_uuid_ids.append(_UUID(pid))
        except (ValueError, TypeError):
            continue

    escaped = (
        keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    pattern = f"%{escaped}%"
    project_map: dict[str, str] = {}
    matched_projects = []
    project_started = time.perf_counter()
    if project_uuid_ids:
        name_rows = (
            await session.execute(
                select(Project.id, Project.name).where(Project.id.in_(project_uuid_ids))
            )
        ).all()
        project_map = {str(row.id): row.name for row in name_rows}
        project_rows = (
            await session.execute(
                select(
                    Project.id,
                    Project.name,
                    Project.description,
                    Project.source_type,
                    Project.status,
                    Project.updated_at,
                )
                .where(
                    Project.id.in_(project_uuid_ids),
                    Project.is_active == True,  # noqa: E712
                    or_(
                        cast(Project.id, Text).ilike(pattern, escape="\\"),
                        Project.name.ilike(pattern, escape="\\"),
                        sa_func.coalesce(Project.description, "").ilike(pattern, escape="\\"),
                    ),
                )
                .order_by(Project.updated_at.desc())
                .limit(limit)
            )
        ).all()
        matched_projects = [
            {
                "id": str(row.id),
                "name": row.name,
                "description": row.description,
                "source_type": row.source_type,
                "status": row.status,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
            for row in project_rows
        ]
    phase_ms["projects"] = (time.perf_counter() - project_started) * 1000

    # 会话关键词搜索直接查当前数据库并在 SQL 层过滤/截断，避免加载全部历史 Session。
    matched_sessions = []
    session_started = time.perf_counter()
    if project_uuid_ids:
        requirement_text_expr = sa_func.coalesce(
            cast(CognitiveSession.config["requirement_text"], Text), ""
        )
        session_rows = (
            await session.execute(
                select(
                    CognitiveSession.session_id,
                    CognitiveSession.project_id,
                    CognitiveSession.config,
                    CognitiveSession.status,
                    CognitiveSession.total_reasoning_steps,
                    CognitiveSession.last_checkpoint_version,
                    CognitiveSession.created_at,
                )
                .where(
                    CognitiveSession.project_id.in_(project_uuid_ids),
                    or_(
                        cast(CognitiveSession.session_id, Text).ilike(pattern, escape="\\"),
                        requirement_text_expr.ilike(pattern, escape="\\"),
                    ),
                )
                .order_by(CognitiveSession.created_at.desc())
                .limit(limit)
            )
        ).all()
        for row in session_rows:
            config = row.config if isinstance(row.config, dict) else {}
            requirement_text = str(config.get("requirement_text") or "")
            matched_sessions.append(
                {
                    "session_id": str(row.session_id),
                    "project_id": str(row.project_id) if row.project_id else "",
                    "project_name": project_map.get(str(row.project_id)) if row.project_id else None,
                    "requirement_text": requirement_text,
                    "status": row.status,
                    "total_reasoning_steps": row.total_reasoning_steps,
                    "last_checkpoint_version": row.last_checkpoint_version,
                    "created_at": row.created_at.isoformat() if row.created_at else "",
                }
            )

    phase_ms["sessions"] = (time.perf_counter() - session_started) * 1000
    knowledge_started = time.perf_counter()
    knowledge = await knowledge_proxy.search_global_knowledge(
        user,
        keyword,
        project_ids,
        node_types=knowledge_types,
        top_k_per_project=max(3, min(10, limit)),
        limit=limit,
        project_names=project_map,
    )
    phase_ms["knowledge"] = (time.perf_counter() - knowledge_started) * 1000
    phase_ms["total"] = (time.perf_counter() - search_started) * 1000

    logger.info(
        "global_search_timing query_chars=%d accessible_projects=%d projects=%d sessions=%d "
        "knowledge=%d degraded=%s phase_ms=%s",
        len(keyword),
        len(project_ids),
        len(matched_projects),
        len(matched_sessions),
        len(knowledge.get("items", [])),
        bool(knowledge.get("degraded")),
        {key: round(value, 2) for key, value in phase_ms.items()},
    )

    return {
        "query": keyword,
        "projects": matched_projects,
        "sessions": matched_sessions,
        "knowledge": knowledge.get("items", []),
        "counts": {
            "projects": len(matched_projects),
            "sessions": len(matched_sessions),
            "knowledge": len(knowledge.get("items", [])),
        },
        "degraded": bool(knowledge.get("degraded")),
        "degraded_reason": knowledge.get("degraded_reason"),
    }


@app.get("/api/v2/me/project-roles")
async def get_my_project_roles(user: CurrentUser):
    """返回当前用户真实项目角色（前端能力门控数据源）。

    frontend 的 /api/v2/auth/verify 直接由 auth-service 返回基础用户信息，
    不包含项目成员关系；由 API service 统一从 project_members/owner 加载后提供。
    """
    is_admin = authz.is_admin_user(user)
    if is_admin:
        return {
            "user_id": str(user.get("user_id") or ""),
            "is_admin": True,
            "project_roles": None,
            "project_scope": None,
        }
    roles = authz.user_project_roles(user)
    return {
        "user_id": str(user.get("user_id") or ""),
        "is_admin": False,
        "project_roles": roles,
        "project_scope": sorted(roles.keys()),
    }


@app.get("/api/v2/projects/portfolio")
async def get_projects_portfolio(
    session: DBSession,
    user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """项目组合视图（Portfolio）：项目列表 + 认知摘要指标。"""
    return await cognition_view.build_portfolio(
        session, user, limit=limit, offset=offset
    )


@app.get("/api/v2/projects/{project_id}/cognition")
async def get_project_cognition(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """项目认知读模型（七维度状态/attention/活动/数据源）。"""
    authz.require_project_access(user, project_id, action="查看项目认知")
    return await cognition_view.build_cognition_view(session, user, project_id)


@app.post("/internal/v2/projects/{project_id}/requirement-code-links/recompute")
async def internal_recompute_requirement_code_links(
    project_id: str,
    request: Request,
    session: DBSession,
):
    """内部入口：由已审批知识关系重算项目需求—代码模块派生关联（幂等）。"""
    expected_key = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
    provided_key = request.headers.get("X-Internal-API-Key", "")
    if not provided_key or not hmac.compare_digest(provided_key, expected_key):
        raise HTTPException(
            status_code=401,
            detail={"error": {"code": "UNAUTHORIZED", "message": "Inner API Key 无效"}},
        )
    try:
        result = await requirement_code_link_sync.recompute_requirement_code_links(
            session,
            project_id,
            knowledge_proxy.knowledge_client,
        )
        await session.commit()
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/internal/v2/projects/{project_id}/cognition")
async def internal_get_project_cognition(
    project_id: str,
    request: Request,
    session: DBSession,
):
    """内部认知读模型：供 integration-service MCP 复用同一 Web 读模型实现。"""
    expected_key = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
    provided_key = request.headers.get("X-Internal-API-Key", "")
    if not provided_key or not hmac.compare_digest(provided_key, expected_key):
        raise HTTPException(
            status_code=401,
            detail={"error": {"code": "UNAUTHORIZED", "message": "Inner API Key 无效"}},
        )
    role = str(request.headers.get("X-User-Role") or "dev").strip().lower()
    if role not in {"admin", "pm", "dev", "viewer"}:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_ROLE", "message": f"非法角色: {role}"}},
        )
    actor_id = str(request.headers.get("X-User-Id") or "system:mcp").strip() or "system:mcp"
    raw_display_name = str(request.headers.get("X-User-Name") or "")
    display_name = unquote(raw_display_name).strip() or actor_id
    is_admin = role == "admin"
    user = {
        "user_id": actor_id,
        "username": display_name,
        "role": "admin" if is_admin else "user",
        "is_active": True,
        "is_superuser": is_admin,
        "project_roles": {project_id: role},
        "project_scope": [project_id],
    }
    authz.require_project_access(user, project_id, action="查看项目认知")
    return await cognition_view.build_cognition_view(session, user, project_id)


@app.get("/api/v2/projects/{project_id}/cognition/watermarks")
async def list_cognition_watermarks(
    project_id: str,
    user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """认知水位列表（历史时间线）。"""
    authz.require_project_access(user, project_id, action="查看认知水位")
    return await knowledge_proxy.list_watermarks(
        user, project_id, limit=limit, offset=offset
    )


@app.post("/api/v2/projects/{project_id}/cognition/watermarks")
async def create_cognition_watermark(
    project_id: str,
    body: dict,
    user: CurrentUser,
):
    """手动创建认知水位（manage 权限）。"""
    authz.require_project_access(user, project_id, manage=True, action="创建认知水位")
    return await knowledge_proxy.create_watermark(user, project_id, body)


@app.get("/api/v2/projects/{project_id}/cognition/changes")
async def get_cognition_changes(
    project_id: str,
    user: CurrentUser,
    from_id: str = Query(alias="from", description="起始水位 ID"),
    to_id: str | None = Query(default="latest", alias="to", description="目标水位 ID 或 latest"),
):
    """查询两个认知水位之间的认知差异。"""
    authz.require_project_access(user, project_id, action="查看认知差异")
    return await knowledge_proxy.diff_watermarks(
        user, project_id, from_id=from_id, to_id=to_id or "latest"
    )


@app.get("/api/v2/projects/{project_id}")
async def get_project(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """获取项目详情。"""
    from uuid import UUID

    from reqradar.kernel.models import Project

    authz.require_project_access(user, project_id, action="查看项目")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    stmt = select(Project).where(Project.id == pid)
    result = await session.execute(stmt)
    project = result.scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")
    return _project_to_response(project)


@app.get("/api/v2/projects/{project_id}/stats")
async def get_project_stats(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """获取项目统计信息 — 会话数、知识数、发布数。

    会话数/发布数按 project_id 本地 COUNT；知识数调用 knowledge-service 统计接口。
    项目不存在时返回全 0，避免额外存在性校验开销。
    """
    from uuid import UUID

    from reqradar.kernel.models import CognitiveSession, RequirementRelease

    authz.require_project_access(user, project_id, action="查看项目统计")
    # 校验 project_id 格式，非法 UUID 直接 400
    try:
        project_uuid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"无效的项目 ID: {project_id}") from exc

    # 三次独立 COUNT 查询（使用 UUID 对象匹配 PG 的 uuid 列类型）
    session_count_stmt = (
        select(func.count())
        .select_from(CognitiveSession)
        .where(CognitiveSession.project_id == project_uuid)
    )
    release_count_stmt = (
        select(func.count())
        .select_from(RequirementRelease)
        .where(RequirementRelease.project_id == project_uuid)
    )

    session_count = (await session.execute(session_count_stmt)).scalar() or 0
    release_count = (await session.execute(release_count_stmt)).scalar() or 0
    try:
        kstats = await knowledge_proxy.project_knowledge_stats(user, project_id)
        knowledge_count = int(kstats.get("approved", kstats.get("total", 0)))
    except HTTPException:
        knowledge_count = 0

    return {
        "session_count": session_count,
        "knowledge_count": knowledge_count,
        "release_count": release_count,
    }


@app.put("/api/v2/projects/{project_id}")
async def update_project(
    project_id: str,
    req: UpdateProjectRequest,
    session: DBSession,
    user: CurrentUser,
):
    """更新项目。"""
    from uuid import UUID

    from reqradar.kernel.models import Project

    authz.require_project_access(user, project_id, manage=True, action="更新项目")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    stmt = select(Project).where(Project.id == pid)
    result = await session.execute(stmt)
    project = result.scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")

    update_data = req.model_dump(exclude_none=True)
    for key, value in update_data.items():
        setattr(project, key, value)

    await session.commit()
    await session.refresh(project)
    return _project_to_response(project)


_DEFAULT_PROJECT_SOURCE_KEY = "main"


def _redact_source_location(location: str | None) -> str | None:
    """脱敏 URL 内嵌凭据，避免审计/列表泄露 token。"""
    from reqradar.kernel.redaction import redact_location

    return redact_location(location)


def _default_project_source_type(project: Any) -> str:
    source_type = getattr(project, "source_type", None)
    if source_type in {"git", "local", "upload"}:
        return str(source_type)
    repo_path = getattr(project, "repo_path", None)
    if repo_path and (Path(str(repo_path)) / ".git").exists():
        return "git"
    return "local"


async def _migrate_legacy_source_rows(session: AsyncSession, project: Any, sources: list[Any]) -> None:
    """把旧 repo_path 索引产生、source_id 为空的代码/提交归属到默认数据源。"""
    from reqradar.kernel.models import CodeModule, GitCommit

    repo_path = str(getattr(project, "repo_path", None) or "")
    target = next((src for src in sources if str(src.location) == repo_path), None)
    if target is None and len(sources) == 1:
        target = sources[0]
    if target is None or target.id is None:
        return
    await session.execute(
        update(CodeModule)
        .where(CodeModule.project_id == project.id, CodeModule.source_id.is_(None))
        .values(source_id=target.id)
    )
    await session.execute(
        update(GitCommit)
        .where(GitCommit.project_id == project.id, GitCommit.source_id.is_(None))
        .values(source_id=target.id)
    )


async def _ensure_default_project_source(session: AsyncSession, project: Any) -> list[Any]:
    """确保项目有数据源：旧项目按 repo_path 懒迁移默认 ProjectSource。"""
    from reqradar.kernel.models import ProjectSource

    rows = list(
        (
            await session.execute(
                select(ProjectSource)
                .where(ProjectSource.project_id == project.id)
                .order_by(ProjectSource.source_key.asc())
            )
        )
        .scalars()
        .all()
    )
    if rows:
        await _migrate_legacy_source_rows(session, project, rows)
        return rows
    repo_path = getattr(project, "repo_path", None)
    if not repo_path:
        return []
    source_type = _default_project_source_type(project)
    validated_location = await _validate_project_source_location(
        source_type, str(repo_path), str(project.id)
    )
    source = ProjectSource(
        project_id=project.id,
        source_key=_DEFAULT_PROJECT_SOURCE_KEY,
        source_type=source_type,
        location=validated_location,
        is_active=True,
        index_git=True,
    )
    session.add(source)
    await session.flush()
    await _migrate_legacy_source_rows(session, project, [source])
    return [source]


def _project_source_to_dict(source: Any) -> dict:
    return {
        "id": str(source.id),
        "project_id": str(source.project_id),
        "source_key": source.source_key,
        "source_type": source.source_type,
        "location": _redact_source_location(source.location),
        "branch": source.branch,
        "pinned_commit": source.pinned_commit,
        "include_patterns": list(source.include_patterns or []),
        "exclude_patterns": list(source.exclude_patterns or []),
        "index_git": bool(source.index_git),
        "is_active": bool(source.is_active),
        "last_indexed_commit": source.last_indexed_commit,
        "last_indexed_at": source.last_indexed_at.isoformat()
        if source.last_indexed_at
        else None,
        "created_at": source.created_at.isoformat() if source.created_at else None,
        "updated_at": source.updated_at.isoformat() if source.updated_at else None,
    }


async def _mark_source_data_stale(session: AsyncSession, pid: Any, sid: Any) -> dict:
    """将某数据源关联的 L1 代码/依赖/关联/提交全部标 stale，返回影响数量。"""
    from reqradar.kernel.models import CodeDependency, CodeModule, GitCommit, RequirementCodeLink

    module_ids = list(
        (
            await session.execute(
                select(CodeModule.id).where(
                    CodeModule.project_id == pid, CodeModule.source_id == sid
                )
            )
        )
        .scalars()
        .all()
    )
    counts = {"code_modules": len(module_ids)}
    if module_ids:
        await session.execute(
            update(CodeModule).where(CodeModule.id.in_(module_ids)).values(is_stale=True)
        )
        await session.execute(
            update(RequirementCodeLink)
            .where(RequirementCodeLink.code_module_id.in_(module_ids))
            .values(is_stale=True)
        )
        await session.execute(
            update(CodeDependency)
            .where(
                (CodeDependency.source_module_id.in_(module_ids))
                | (CodeDependency.target_module_id.in_(module_ids))
            )
            .values(is_stale=True)
        )
    result = await session.execute(
        update(GitCommit)
        .where(GitCommit.project_id == pid, GitCommit.source_id == sid)
        .values(is_stale=True)
    )
    counts["git_commits"] = int(getattr(result, "rowcount", 0) or 0)
    return counts


@app.get("/api/v2/projects/{project_id}/sources")
async def list_project_sources(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """列出项目多仓库数据源配置。"""
    from uuid import UUID

    from reqradar.kernel.models import Project, ProjectSource

    authz.require_project_access(user, project_id, action="查看项目数据源")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    rows = list(
        (
            await session.execute(
                select(ProjectSource)
                .where(ProjectSource.project_id == pid)
                .order_by(ProjectSource.source_key.asc())
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        project = await session.get(Project, pid)
        if project is not None:
            try:
                rows = await _ensure_default_project_source(session, project)
                if rows:
                    await session.commit()
            except IntegrityError:
                # 并发 GET/index 同时补默认数据源时回滚并读取已创建行
                await session.rollback()
                rows = list(
                    (
                        await session.execute(
                            select(ProjectSource)
                            .where(ProjectSource.project_id == pid)
                            .order_by(ProjectSource.source_key.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
            except HTTPException:
                await session.rollback()
                rows = []
    return {"items": [_project_source_to_dict(row) for row in rows]}


@app.post("/api/v2/projects/{project_id}/sources", status_code=201)
async def create_project_source(
    project_id: str,
    req: ProjectSourceRequest,
    session: DBSession,
    user: CurrentUser,
):
    """新增项目数据源（多仓库配置）。"""
    import re as _re
    from uuid import UUID

    from reqradar.cognition.tasks import write_operation_audit
    from reqradar.kernel.models import Project, ProjectSource

    authz.require_project_access(user, project_id, manage=True, action="配置项目数据源")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    project = (
        await session.execute(select(Project).where(Project.id == pid))
    ).scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")
    key = req.source_key.strip().strip("/")
    if not key or key in {".", ".."} or not _re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", key):
        raise HTTPException(
            status_code=400,
            detail="source_key 仅支持字母/数字/下划线/中划线，且不能为 . 或 ..",
        )
    if req.source_type not in {"git", "local", "upload"}:
        raise HTTPException(status_code=400, detail="source_type 仅支持 git/local/upload")
    location = await _validate_project_source_location(
        req.source_type, req.location, project_id
    )
    if req.pinned_commit and not _re.match(r"^[0-9a-fA-F]{7,64}$", req.pinned_commit):
        raise HTTPException(status_code=400, detail="pinned_commit 必须为合法 commit SHA")
    existing = (
        await session.execute(
            select(ProjectSource).where(
                ProjectSource.project_id == pid,
                ProjectSource.source_key == key,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail=f"数据源 {key} 已存在")
    source = ProjectSource(
        project_id=pid,
        source_key=key,
        source_type=req.source_type,
        location=location,
        branch=req.branch,
        pinned_commit=req.pinned_commit,
        include_patterns=list(req.include_patterns or []),
        exclude_patterns=list(req.exclude_patterns or []),
        index_git=bool(req.index_git),
        is_active=bool(req.is_active),
    )
    session.add(source)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=f"数据源 {key} 已存在") from exc
    await write_operation_audit(
        session,
        project_id=pid,
        actor=str(user.get("user_id") or user.get("username") or "unknown"),
        action="create_project_source",
        target_type="project_source",
        target_id=str(source.id),
        detail={
            "source_key": key,
            "source_type": req.source_type,
            "location": _redact_source_location(source.location),
        },
    )
    await session.commit()
    await session.refresh(source)
    return _project_source_to_dict(source)


@app.put("/api/v2/projects/{project_id}/sources/{source_id}")
async def update_project_source(
    project_id: str,
    source_id: str,
    req: ProjectSourceUpdateRequest,
    session: DBSession,
    user: CurrentUser,
):
    """更新项目数据源配置。"""
    from uuid import UUID

    from reqradar.cognition.tasks import write_operation_audit
    from reqradar.kernel.models import ProjectSource

    authz.require_project_access(user, project_id, manage=True, action="更新项目数据源")
    try:
        pid = UUID(project_id)
        sid = UUID(source_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目或数据源 ID") from exc
    source = (
        await session.execute(
            select(ProjectSource).where(
                ProjectSource.project_id == pid, ProjectSource.id == sid
            )
        )
    ).scalar_one_or_none()
    if source is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    patch = req.model_dump(exclude_unset=True)
    pinned_commit = patch.get("pinned_commit")
    if pinned_commit:
        import re as _re

        if not _re.match(r"^[0-9a-fA-F]{7,64}$", str(pinned_commit)):
            raise HTTPException(status_code=400, detail="pinned_commit 必须为合法 commit SHA")
    if "location" in patch:
        location_value = str(patch.get("location") or "").strip()
        if not location_value:
            raise HTTPException(status_code=400, detail="location 不能为空")
        if "***@" in location_value or "***" in location_value:
            raise HTTPException(status_code=400, detail="不能回写脱敏后的数据源地址")
        patch["location"] = await _validate_project_source_location(
            str(source.source_type), location_value, project_id
        )
    was_active = bool(source.is_active)
    index_identity_changed = any(
        key in patch and patch.get(key) != getattr(source, key)
        for key in ("location", "branch", "pinned_commit")
    )
    for key in ("include_patterns", "exclude_patterns", "index_git", "is_active"):
        if key in patch and patch[key] is None:
            raise HTTPException(status_code=400, detail=f"{key} 不能为 null")
    for key, value in patch.items():
        setattr(source, key, value)
    source.updated_at = datetime.now(UTC)
    deactivated = was_active and not bool(source.is_active)
    stale_counts = {"code_modules": 0, "git_commits": 0}
    source_key = source.source_key
    if index_identity_changed or deactivated:
        source.last_indexed_commit = None
        source.last_indexed_at = None
        stale_counts = await _mark_source_data_stale(session, pid, source.id)
        from reqradar.kernel.models import Project

        project = await session.get(Project, pid)
        if project is not None:
            project.status = "stale"
            project.updated_at = datetime.now(UTC)
    await write_operation_audit(
        session,
        project_id=pid,
        actor=str(user.get("user_id") or user.get("username") or "unknown"),
        action="update_project_source",
        target_type="project_source",
        target_id=str(source.id),
        detail={
            "patch": {
                key: (
                    _redact_source_location(value)
                    if key == "location"
                    else value
                )
                for key, value in patch.items()
            },
            "stale_counts": stale_counts,
        },
    )
    await session.commit()
    await session.refresh(source)
    if index_identity_changed or deactivated:
        await knowledge_proxy.reconcile_source_freshness(
            user, project_id, {f"repo:{project_id}:{source_key}": "__stale__"}
        )
    return _project_source_to_dict(source)


@app.delete("/api/v2/projects/{project_id}/sources/{source_id}", status_code=204)
async def delete_project_source(
    project_id: str,
    source_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """删除项目数据源配置（索引数据保留，后续构建不再包含该源）。"""
    from uuid import UUID

    from reqradar.cognition.tasks import write_operation_audit
    from reqradar.kernel.models import ProjectSource

    authz.require_project_access(user, project_id, manage=True, action="删除项目数据源")
    try:
        pid = UUID(project_id)
        sid = UUID(source_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目或数据源 ID") from exc
    source = (
        await session.execute(
            select(ProjectSource).where(
                ProjectSource.project_id == pid, ProjectSource.id == sid
            )
        )
    ).scalar_one_or_none()
    if source is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    key = source.source_key
    # 删除前把该数据源产生的 L1 数据标 stale，避免旧索引继续参与影响分析
    stale_counts = await _mark_source_data_stale(session, pid, sid)
    from reqradar.kernel.models import Project

    project = await session.get(Project, pid)
    if project is not None:
        project.status = "stale"
        project.updated_at = datetime.now(UTC)
    await session.delete(source)
    await write_operation_audit(
        session,
        project_id=pid,
        actor=str(user.get("user_id") or user.get("username") or "unknown"),
        action="delete_project_source",
        target_type="project_source",
        target_id=source_id,
        detail={"source_key": key, "stale_counts": stale_counts},
    )
    await session.commit()
    await knowledge_proxy.reconcile_source_freshness(
        user, project_id, {f"repo:{project_id}:{key}": "__deleted__"}
    )


@app.post("/api/v2/projects/{project_id}/cognition-build/tasks", status_code=201)
async def create_cognition_build_task_api(
    project_id: str,
    req: CognitionBuildTaskRequest,
    session: DBSession,
    user: CurrentUser,
):
    """创建认知构建任务（索引/依赖/Git/关联/治理异步执行）。"""
    from uuid import UUID

    from reqradar.cognition.tasks import create_cognition_build_task, task_to_dict
    from reqradar.kernel.models import CognitionBuildStep, Project

    authz.require_project_access(user, project_id, manage=True, action="创建认知构建任务")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    project = (
        await session.execute(select(Project).where(Project.id == pid))
    ).scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")
    sources = await _ensure_default_project_source(session, project)
    active_sources = sum(1 for src in sources if src.is_active)
    if active_sources == 0:
        raise HTTPException(
            status_code=400,
            detail="项目未配置启用的数据源，请先在项目数据源中配置至少一个仓库",
        )
    task = await create_cognition_build_task(
        session,
        project_id=pid,
        actor=str(user.get("user_id") or user.get("username") or "unknown"),
        trigger=req.trigger,
        options=req.options,
        idempotency_key=req.idempotency_key,
    )
    await session.commit()
    steps = list(
        (
            await session.execute(
                select(CognitionBuildStep)
                .where(CognitionBuildStep.task_id == task.id)
                .order_by(CognitionBuildStep.step_order.asc())
            )
        )
        .scalars()
        .all()
    )
    return task_to_dict(task, steps)


@app.get("/api/v2/projects/{project_id}/cognition-build/tasks")
async def list_cognition_build_tasks_api(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
    limit: int = 20,
    offset: int = 0,
):
    """列出项目认知构建任务。"""
    from uuid import UUID

    from reqradar.cognition.tasks import task_to_dict
    from reqradar.kernel.models import CognitionBuildStep, CognitionBuildTask

    authz.require_project_access(user, project_id, action="查看认知构建任务")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    limit = max(1, min(int(limit), 100))
    offset = max(0, int(offset))
    tasks = list(
        (
            await session.execute(
                select(CognitionBuildTask)
                .where(CognitionBuildTask.project_id == pid)
                .order_by(CognitionBuildTask.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    items = []
    for task in tasks:
        steps = list(
            (
                await session.execute(
                    select(CognitionBuildStep)
                    .where(CognitionBuildStep.task_id == task.id)
                    .order_by(CognitionBuildStep.step_order.asc())
                )
            )
            .scalars()
            .all()
        )
        items.append(task_to_dict(task, steps))
    return {"items": items, "limit": limit, "offset": offset}


@app.get("/api/v2/projects/{project_id}/cognition-build/tasks/{task_id}")
async def get_cognition_build_task_api(
    project_id: str,
    task_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """获取认知构建任务详情（含步骤与统计）。"""
    from uuid import UUID

    from reqradar.cognition.tasks import task_to_dict
    from reqradar.kernel.models import CognitionBuildStep, CognitionBuildTask

    authz.require_project_access(user, project_id, action="查看认知构建任务")
    try:
        pid = UUID(project_id)
        tid = UUID(task_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目或任务 ID") from exc
    task = (
        await session.execute(
            select(CognitionBuildTask).where(
                CognitionBuildTask.project_id == pid, CognitionBuildTask.id == tid
            )
        )
    ).scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="认知构建任务不存在")
    steps = list(
        (
            await session.execute(
                select(CognitionBuildStep)
                .where(CognitionBuildStep.task_id == tid)
                .order_by(CognitionBuildStep.step_order.asc())
            )
        )
        .scalars()
        .all()
    )
    return task_to_dict(task, steps)


@app.post("/api/v2/projects/{project_id}/cognition-build/tasks/{task_id}/cancel")
async def cancel_cognition_build_task_api(
    project_id: str,
    task_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """取消尚未完成的认知构建任务。"""
    from uuid import UUID

    from reqradar.cognition.tasks import task_to_dict, write_operation_audit
    from reqradar.kernel.models import CognitionBuildStep, CognitionBuildTask

    authz.require_project_access(user, project_id, manage=True, action="取消认知构建任务")
    try:
        pid = UUID(project_id)
        tid = UUID(task_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目或任务 ID") from exc
    task = (
        await session.execute(
            select(CognitionBuildTask).where(
                CognitionBuildTask.project_id == pid, CognitionBuildTask.id == tid
            )
        )
    ).scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="认知构建任务不存在")
    if task.status in {"succeeded", "failed"}:
        raise HTTPException(status_code=409, detail="任务已结束，无法取消")
    steps = list(
        (
            await session.execute(
                select(CognitionBuildStep)
                .where(CognitionBuildStep.task_id == tid)
                .order_by(CognitionBuildStep.step_order.asc())
            )
        )
        .scalars()
        .all()
    )
    if task.status == "cancelled":
        return task_to_dict(task, steps)
    task.status = "cancelled"
    task.finished_at = datetime.now(UTC)
    task.lease_owner = None
    task.lease_expires_at = None
    now_cancel = datetime.now(UTC)
    for step in steps:
        if step.status in {"pending", "running"}:
            step.status = "cancelled"
            step.finished_at = now_cancel
    await write_operation_audit(
        session,
        project_id=pid,
        actor=str(user.get("user_id") or user.get("username") or "unknown"),
        action="cancel_build_task",
        target_type="cognition_build_task",
        target_id=str(tid),
        task_id=tid,
    )
    await session.commit()
    return task_to_dict(task, steps)


@app.get("/api/v2/projects/{project_id}/evaluation/tasks")
async def list_evaluation_tasks(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
    include_holdout: bool = Query(default=False),
    category: str | None = Query(default=None),
    split: str | None = Query(default=None),
    limit: int = 100,
    offset: int = 0,
):
    """列出评测任务（默认隐藏 holdout，仅 manage 可显式包含）。"""
    from uuid import UUID

    from reqradar.kernel.models import EvaluationTask
    from services.api.evaluation import task_to_dict

    authz.require_project_access(user, project_id, action="查看评测任务")
    can_manage = authz.is_admin_user(user) or authz.project_role(user, project_id) in authz.MANAGE_ROLES
    if include_holdout and not can_manage:
        raise HTTPException(status_code=403, detail="仅项目管理者可查看 holdout 评测任务")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    clauses = [EvaluationTask.project_id == pid]
    if category:
        clauses.append(EvaluationTask.category == category)
    if split:
        clauses.append(EvaluationTask.split == split)
    if not can_manage or not include_holdout:
        clauses.append(EvaluationTask.split == "dev")
    rows = list(
        (
            await session.execute(
                select(EvaluationTask)
                .where(*clauses)
                .order_by(EvaluationTask.created_at.asc())
                .limit(max(1, min(int(limit), 200)))
                .offset(max(0, int(offset)))
            )
        )
        .scalars()
        .all()
    )
    return {"items": [task_to_dict(t) for t in rows], "include_holdout": bool(include_holdout)}


@app.post("/api/v2/projects/{project_id}/evaluation/tasks", status_code=201)
async def create_evaluation_task(
    project_id: str,
    req: EvaluationTaskRequest,
    session: DBSession,
    user: CurrentUser,
):
    """创建评测任务与金标定义（独立于知识库）。"""
    from uuid import UUID

    from reqradar.cognition.tasks import write_operation_audit
    from reqradar.kernel.models import EvaluationTask, Project
    from services.api.evaluation import task_to_dict

    authz.require_project_access(user, project_id, manage=True, action="创建评测任务")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    project = (await session.execute(select(Project).where(Project.id == pid))).scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")
    from reqradar.evaluation.protocol import TASK_CATEGORIES

    if req.category not in TASK_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"category 非法: {req.category}")
    if req.split not in {"dev", "holdout"}:
        raise HTTPException(status_code=400, detail="split 仅支持 dev/holdout")
    if req.status not in {"draft", "reviewed", "locked"}:
        raise HTTPException(status_code=400, detail="status 仅支持 draft/reviewed/locked")
    existing = (
        await session.execute(
            select(EvaluationTask).where(
                EvaluationTask.project_id == pid, EvaluationTask.task_key == req.task_key
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail=f"评测任务 {req.task_key} 已存在")
    task = EvaluationTask(
        project_id=pid,
        task_key=req.task_key,
        category=req.category,
        difficulty=req.difficulty,
        split=req.split,
        status=req.status,
        title=req.title,
        prompt=req.prompt,
        repo_scope=list(req.repo_scope or []),
        snapshot_ref=dict(req.snapshot_ref or {}),
        source_provenance=dict(req.source_provenance or {}),
        gold_items=list(req.gold_items or []),
        negative_examples=list(req.negative_examples or []),
        rubric=dict(req.rubric or {}),
        exclusion_list=list(req.exclusion_list or []),
        created_by=str(user.get("user_id") or user.get("username") or "unknown"),
    )
    session.add(task)
    await session.flush()
    await write_operation_audit(
        session,
        project_id=pid,
        actor=task.created_by,
        action="create_evaluation_task",
        target_type="evaluation_task",
        target_id=str(task.id),
        detail={"task_key": task.task_key, "split": task.split, "category": task.category},
    )
    await session.commit()
    await session.refresh(task)
    return task_to_dict(task)


@app.put("/api/v2/projects/{project_id}/evaluation/tasks/{task_id}")
async def update_evaluation_task(
    project_id: str,
    task_id: str,
    req: EvaluationTaskUpdateRequest,
    session: DBSession,
    user: CurrentUser,
):
    """更新评测任务（locked 任务不可修改；仅更新显式提交字段）。"""
    from uuid import UUID

    from reqradar.cognition.tasks import write_operation_audit
    from reqradar.kernel.models import EvaluationTask
    from services.api.evaluation import task_to_dict

    authz.require_project_access(user, project_id, manage=True, action="更新评测任务")
    try:
        pid = UUID(project_id)
        tid = UUID(task_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目或任务 ID") from exc
    task = (
        await session.execute(
            select(EvaluationTask).where(
                EvaluationTask.project_id == pid, EvaluationTask.id == tid
            )
        )
    ).scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="评测任务不存在")
    if task.status == "locked":
        raise HTTPException(status_code=409, detail="评测任务已锁定，不可修改")
    from reqradar.evaluation.protocol import TASK_CATEGORIES

    patch = {
        key: value
        for key, value in req.model_dump(exclude_unset=True).items()
        if key != "task_key"
    }
    if any(value is None for value in patch.values()):
        raise HTTPException(status_code=400, detail="更新字段不能为 null")
    if "category" in patch and patch["category"] not in TASK_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"category 非法: {patch['category']}")
    if "split" in patch and patch["split"] not in {"dev", "holdout"}:
        raise HTTPException(status_code=400, detail="split 仅支持 dev/holdout")
    if "status" in patch:
        if patch["status"] == "locked":
            raise HTTPException(status_code=400, detail="请使用锁定接口锁定评测任务")
        if patch["status"] not in {"draft", "reviewed"}:
            raise HTTPException(status_code=400, detail="status 仅支持 draft/reviewed，锁定请用 /lock")
    allowed_keys = (
        "category",
        "difficulty",
        "split",
        "status",
        "title",
        "prompt",
        "repo_scope",
        "snapshot_ref",
        "source_provenance",
        "gold_items",
        "negative_examples",
        "rubric",
        "exclusion_list",
    )
    before_summary: dict[str, str] = {}
    after_summary: dict[str, str] = {}
    for key in allowed_keys:
        if key not in patch:
            continue
        before_summary[key] = str(getattr(task, key))[:300]
        setattr(task, key, patch[key])
        after_summary[key] = str(getattr(task, key))[:300]
    task.updated_at = datetime.now(UTC)
    await write_operation_audit(
        session,
        project_id=pid,
        actor=str(user.get("user_id") or user.get("username") or "unknown"),
        action="update_evaluation_task",
        target_type="evaluation_task",
        target_id=str(task.id),
        detail={
            "task_key": task.task_key,
            "fields": sorted(before_summary.keys()),
            "before": before_summary,
            "after": after_summary,
        },
    )
    await session.commit()
    await session.refresh(task)
    return task_to_dict(task)


@app.post("/api/v2/projects/{project_id}/evaluation/tasks/{task_id}/lock")
async def lock_evaluation_task(
    project_id: str,
    task_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """锁定评测任务与金标（锁定后不可再修改）。"""
    from uuid import UUID

    from reqradar.cognition.tasks import write_operation_audit
    from reqradar.kernel.models import EvaluationTask
    from services.api.evaluation import task_to_dict

    authz.require_project_access(user, project_id, manage=True, action="锁定评测任务")
    try:
        pid = UUID(project_id)
        tid = UUID(task_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目或任务 ID") from exc
    task = (
        await session.execute(
            select(EvaluationTask).where(
                EvaluationTask.project_id == pid, EvaluationTask.id == tid
            )
        )
    ).scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="评测任务不存在")
    task.status = "locked"
    task.updated_at = datetime.now(UTC)
    await write_operation_audit(
        session,
        project_id=pid,
        actor=str(user.get("user_id") or user.get("username") or "unknown"),
        action="lock_evaluation_task",
        target_type="evaluation_task",
        target_id=str(tid),
        detail={"task_key": task.task_key, "split": task.split},
    )
    await session.commit()
    await session.refresh(task)
    return task_to_dict(task)


@app.get("/api/v2/projects/{project_id}/evaluation/pack")
async def export_evaluation_pack(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
    include_holdout: bool = Query(default=False),
):
    """导出评测任务包（JSON，默认隐藏 holdout）。"""
    from uuid import UUID

    from reqradar.kernel.models import EvaluationTask
    from services.api.evaluation import task_to_dict

    authz.require_project_access(user, project_id, action="导出评测任务包")
    can_manage = authz.is_admin_user(user) or authz.project_role(user, project_id) in authz.MANAGE_ROLES
    if include_holdout and not can_manage:
        raise HTTPException(status_code=403, detail="仅项目管理者可导出 holdout 评测任务")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    clauses = [EvaluationTask.project_id == pid]
    if not (can_manage and include_holdout):
        clauses.append(EvaluationTask.split == "dev")
    rows = list(
        (
            await session.execute(
                select(EvaluationTask).where(*clauses).order_by(EvaluationTask.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return {"project_id": project_id, "tasks": [task_to_dict(t) for t in rows]}


@app.post("/api/v2/projects/{project_id}/evaluation/pack/import")
async def import_evaluation_pack(
    project_id: str,
    req: EvaluationPackRequest,
    session: DBSession,
    user: CurrentUser,
):
    """导入评测任务包：锁定任务跳过，其余按 task_key 新增或更新。"""
    from uuid import UUID

    from reqradar.cognition.tasks import write_operation_audit
    from reqradar.kernel.models import EvaluationTask, Project

    authz.require_project_access(user, project_id, manage=True, action="导入评测任务包")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    project = (await session.execute(select(Project).where(Project.id == pid))).scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")
    existing_tasks = {
        row.task_key: row
        for row in (
            await session.execute(select(EvaluationTask).where(EvaluationTask.project_id == pid))
        )
        .scalars()
        .all()
    }
    actor = str(user.get("user_id") or user.get("username") or "unknown")
    created = updated = skipped = 0
    errors: list[dict] = []
    seen_keys: set[str] = set()
    from reqradar.evaluation.protocol import TASK_CATEGORIES

    for item in req.tasks:
        key = str(item.task_key or "").strip()
        if not key:
            errors.append({"task_key": item.task_key, "error": "task_key 不能为空"})
            continue
        if key in seen_keys:
            errors.append({"task_key": key, "error": "任务包内 task_key 重复"})
            continue
        seen_keys.add(key)
        if item.category not in TASK_CATEGORIES:
            errors.append({"task_key": key, "error": f"category 非法: {item.category}"})
            continue
        if item.split not in {"dev", "holdout"}:
            errors.append({"task_key": key, "error": "split 仅支持 dev/holdout"})
            continue
        if item.status not in {"draft", "reviewed", "locked"}:
            errors.append({"task_key": key, "error": "status 仅支持 draft/reviewed/locked"})
            continue
        invalid_gold = next(
            (
                g
                for g in (item.gold_items or [])
                if not isinstance(g, dict)
                or not str(g.get("layer") or "").strip()
                or not str(g.get("statement") or "").strip()
            ),
            None,
        )
        if invalid_gold is not None:
            errors.append({"task_key": key, "error": "gold_items 每项需包含 layer 与 statement"})
            continue
        existing = existing_tasks.get(item.task_key)
        if existing is not None and existing.status == "locked":
            skipped += 1
            continue
        if existing is None:
            existing = EvaluationTask(
                project_id=pid,
                task_key=item.task_key,
                category=item.category,
                created_by=actor,
            )
            session.add(existing)
            existing_tasks[item.task_key] = existing
            created += 1
        else:
            updated += 1
        existing.category = item.category
        existing.difficulty = item.difficulty
        existing.split = item.split
        existing.status = item.status
        existing.title = item.title
        existing.prompt = item.prompt
        existing.repo_scope = list(item.repo_scope or [])
        existing.snapshot_ref = dict(item.snapshot_ref or {})
        existing.source_provenance = dict(item.source_provenance or {})
        existing.gold_items = list(item.gold_items or [])
        existing.negative_examples = list(item.negative_examples or [])
        existing.rubric = dict(item.rubric or {})
        existing.exclusion_list = list(item.exclusion_list or [])
        existing.updated_at = datetime.now(UTC)
    await write_operation_audit(
        session,
        project_id=pid,
        actor=actor,
        action="import_evaluation_pack",
        target_type="evaluation_pack",
        detail={"created": created, "updated": updated, "skipped": skipped, "errors": errors},
    )
    await session.commit()
    return {
        "project_id": project_id,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "errors": errors,
    }


@app.post("/api/v2/projects/{project_id}/evaluation/runs", status_code=201)
async def create_evaluation_run(
    project_id: str,
    req: EvaluationRunRequest,
    session: DBSession,
    user: CurrentUser,
):
    """登记评测运行记录（A/B/C 答案、trace、评分），不写入知识库。"""
    from uuid import UUID

    from reqradar.kernel.models import EvaluationRun, EvaluationTask
    from services.api.evaluation import run_to_dict

    authz.require_project_access(user, project_id, write=True, action="登记评测运行")
    try:
        pid = UUID(project_id)
        tid = UUID(req.task_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目或任务 ID") from exc
    if req.arm not in {"A", "B", "C"}:
        raise HTTPException(status_code=400, detail="arm 仅支持 A/B/C")
    task = (
        await session.execute(
            select(EvaluationTask).where(
                EvaluationTask.project_id == pid, EvaluationTask.id == tid
            )
        )
    ).scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="评测任务不存在")
    if task.split == "holdout":
        authz.require_project_access(user, project_id, manage=True, action="登记 holdout 评测运行")
    from reqradar.evaluation.protocol import score_output

    output_payload = dict(req.output or {})
    # 评分始终由服务端按任务金标与输出正文确定性计算，不接受调用方自带 score 覆盖。
    score_payload = score_output(
        {
            "gold_items": list(task.gold_items or []),
            "negative_examples": list(task.negative_examples or []),
            "exclusion_list": list(task.exclusion_list or []),
            "rubric": dict(task.rubric or {}),
        },
        output_payload,
    )
    run = EvaluationRun(
        project_id=pid,
        task_id=tid,
        arm=req.arm,
        repeat_index=req.repeat_index,
        status=req.status,
        model=req.model,
        harness_version=req.harness_version,
        config=dict(req.config or {}),
        output=output_payload,
        trace=dict(req.trace or {}),
        tokens=req.tokens,
        duration_ms=req.duration_ms,
        score=score_payload,
        created_by=str(user.get("user_id") or user.get("username") or "unknown"),
    )
    session.add(run)
    await session.flush()
    from reqradar.cognition.tasks import write_operation_audit

    await write_operation_audit(
        session,
        project_id=pid,
        actor=run.created_by,
        action="create_evaluation_run",
        target_type="evaluation_run",
        target_id=str(run.id),
        detail={
            "task_id": str(tid),
            "arm": run.arm,
            "status": run.status,
            "model": run.model,
            "harness_version": run.harness_version,
        },
    )
    await session.commit()
    await session.refresh(run)
    return run_to_dict(run)


@app.get("/api/v2/projects/{project_id}/evaluation/runs")
async def list_evaluation_runs(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
    task_id: str | None = Query(default=None),
    arm: str | None = Query(default=None),
    limit: int = 100,
    offset: int = 0,
):
    """列出评测运行记录（holdout 运行仅 manage 可见）。"""
    from uuid import UUID

    from reqradar.kernel.models import EvaluationRun, EvaluationTask
    from services.api.evaluation import run_to_dict

    authz.require_project_access(user, project_id, action="查看评测运行")
    can_manage = authz.is_admin_user(user) or authz.project_role(user, project_id) in authz.MANAGE_ROLES
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    clauses = [EvaluationRun.project_id == pid]
    if not can_manage:
        clauses.append(EvaluationTask.split != "holdout")
    if task_id:
        try:
            clauses.append(EvaluationRun.task_id == UUID(task_id))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="无效的 task_id") from exc
    if arm:
        if arm not in {"A", "B", "C"}:
            raise HTTPException(status_code=400, detail="arm 仅支持 A/B/C")
        clauses.append(EvaluationRun.arm == arm)
    rows = (
        await session.execute(
            select(EvaluationRun, EvaluationTask)
            .join(EvaluationTask, EvaluationRun.task_id == EvaluationTask.id)
            .where(*clauses)
            .order_by(EvaluationRun.created_at.desc())
            .limit(max(1, min(int(limit), 500)))
            .offset(max(0, int(offset)))
        )
    ).all()
    items = [run_to_dict(run) for run, _task in rows]
    return {"items": items, "limit": max(1, min(int(limit), 500)), "offset": max(0, int(offset))}


@app.get("/api/v2/projects/{project_id}/evaluation/report")
async def get_evaluation_report(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
    include_holdout: bool = Query(default=False),
    harness_version: str | None = Query(
        default=None, max_length=64, description="按运行批次过滤"
    ),
):
    """按组别聚合评测报告（默认排除 holdout，可按运行批次过滤）。"""
    from uuid import UUID

    from reqradar.kernel.models import EvaluationRun, EvaluationTask
    from services.api.evaluation import aggregate_report, filter_report_rows

    authz.require_project_access(user, project_id, action="查看评测报告")
    can_manage = authz.is_admin_user(user) or authz.project_role(user, project_id) in authz.MANAGE_ROLES
    if include_holdout and not can_manage:
        raise HTTPException(status_code=403, detail="仅项目管理者可查看 holdout 报告")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    rows = (
        await session.execute(
            select(EvaluationRun, EvaluationTask)
            .join(EvaluationTask, EvaluationRun.task_id == EvaluationTask.id)
            .where(EvaluationRun.project_id == pid)
        )
    ).all()
    filtered, harness_versions = filter_report_rows(
        list(rows),
        can_manage=can_manage,
        include_holdout=include_holdout,
        harness_version=harness_version,
    )
    report = aggregate_report(filtered)
    report["project_id"] = project_id
    report["include_holdout"] = bool(include_holdout and can_manage)
    report["harness_version"] = harness_version or None
    report["available_harness_versions"] = harness_versions
    return report


@app.delete("/api/v2/projects/{project_id}", status_code=204)
async def delete_project(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """删除项目（软删除）。"""
    from uuid import UUID

    from reqradar.kernel.models import Project

    authz.require_project_access(user, project_id, manage=True, action="删除项目")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    stmt = select(Project).where(Project.id == pid)
    result = await session.execute(stmt)
    project = result.scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")

    # 先归档 knowledge-service 中该项目知识（保留审计/历史，避免孤儿知识）。
    # 归档失败时不完成停用：置为 deactivating 并返回 503，客户端可重试 DELETE 补偿。
    try:
        await knowledge_proxy.archive_project_knowledge(user, project_id, reason="project_deleted")
    except Exception as exc:  # noqa: BLE001 - 归档失败必须阻断停用
        detail = getattr(exc, "detail", None) or str(exc)
        logger.error(
            "项目删除前归档知识失败，项目标记 deactivating 等待重试: project=%s error=%s",
            project_id,
            detail,
        )
        project.status = "deactivating"
        await session.commit()
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "code": "PROJECT_ARCHIVE_FAILED",
                    "message": "项目知识归档失败，项目未停用，请稍后重试删除操作",
                    "details": {"project_id": project_id},
                }
            },
        ) from exc

    project.is_active = False
    project.status = "archived"
    await session.commit()


def _project_to_response(project) -> ProjectResponse:
    """将 ORM 对象转换为响应模型。"""

    return ProjectResponse(
        id=str(project.id),
        name=project.name,
        description=project.description,
        source_type=project.source_type,
        status=project.status,
        repo_path=project.repo_path,
        owner_id=str(project.owner_id) if project.owner_id else None,
        profile_data=project_profile.normalize_scan_artifact(project.profile_data),
        indexed_at=project.indexed_at.isoformat() if project.indexed_at else None,
        created_at=project.created_at.isoformat() if project.created_at else "",
        updated_at=project.updated_at.isoformat() if project.updated_at else "",
    )


# ---------------------------------------------------------------------------
# Release 路由（直连 PG）
# ---------------------------------------------------------------------------


class CreateReleaseRequest(BaseModel):
    """创建发布记录请求。"""

    project_id: str = Field(description="关联项目 ID")
    release_code: str = Field(description="发布编码")
    version: int = Field(default=1, description="版本号")
    title: str = Field(default="", description="标题")
    content: str = Field(default="", description="发布内容")


def _release_to_dict(release) -> dict:
    """将 RequirementRelease ORM 对象转换为字典。"""
    return {
        "id": release.id,
        "project_id": str(release.project_id),
        "release_code": release.release_code,
        "version": release.version,
        "title": release.title,
        "content": release.content,
        "status": release.status,
        "published_at": release.published_at.isoformat() if release.published_at else None,
        "archived_at": release.archived_at.isoformat() if release.archived_at else None,
        "created_at": release.created_at.isoformat() if release.created_at else "",
        "updated_at": release.updated_at.isoformat() if release.updated_at else "",
    }


class RequirementDocumentDraftRequest(BaseModel):
    """直接填写原始需求正文创建/更新草稿请求。"""

    title: str = Field(description="原始需求标题")
    content: str = Field(description="原始需求正文")
    requirement_document_id: int | None = Field(default=None, description="已有需求文档 ID")
    release_code: str | None = Field(default=None, description="可选稳定需求标识")


class RequirementPublishRequest(BaseModel):
    """需求发布请求：发布原始需求，不自动挂靠研发资产/代码。"""

    requirement_document_id: int
    session_id: str | None = None
    base_release_id: int | None = None
    title: str | None = None
    content: str | None = None
    priority: str | None = None
    module: str | None = None
    acceptance_criteria: str | None = None
    source_doc: str | None = None
    release_code: str | None = None
    analysis_summary: str | None = None
    confirmed_evidence: list[dict[str, Any]] = Field(default_factory=list)
    confirmed_doc_refs: list[dict[str, Any]] = Field(default_factory=list)
    confirmed_knowledge_node_ids: list[Any] = Field(default_factory=list)


@app.get("/api/v2/projects/{project_id}/requirements")
async def list_project_requirements(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """列出项目需求文档（草稿/已发布版本摘要）。"""
    from uuid import UUID

    from services.api import requirement_workflow

    authz.require_project_access(user, project_id, action="查看需求列表")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    return await requirement_workflow.list_requirements(
        session, pid, limit=limit, offset=offset
    )


@app.get("/api/v2/projects/{project_id}/requirements/{requirement_document_id}")
async def get_project_requirement(
    project_id: str,
    requirement_document_id: int,
    session: DBSession,
    user: CurrentUser,
):
    """获取需求详情、工作草稿与已发布版本历史。"""
    from uuid import UUID

    from services.api import requirement_workflow

    authz.require_project_access(user, project_id, action="查看需求详情")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    return await requirement_workflow.get_requirement_detail(
        session, pid, requirement_document_id
    )


@app.post("/api/v2/projects/{project_id}/requirements/documents", status_code=201)
async def create_requirement_document_draft(
    project_id: str,
    req: RequirementDocumentDraftRequest,
    session: DBSession,
    user: CurrentUser,
):
    """直接填写原始需求正文并创建/更新 RequirementDocument 草稿。"""
    from uuid import UUID

    from reqradar.kernel.models import Project
    from services.api import requirement_workflow

    authz.require_project_access(user, project_id, write=True, action="创建需求草稿")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    if not await session.get(Project, pid):
        raise HTTPException(status_code=404, detail="项目不存在")
    doc = await requirement_workflow.create_text_requirement_draft(
        session,
        project_id=pid,
        user=user,
        title=req.title,
        content=req.content,
        requirement_document_id=req.requirement_document_id,
        release_code=req.release_code,
    )
    await session.commit()
    await session.refresh(doc)
    return {
        "requirement_document_id": doc.id,
        "document": requirement_workflow.requirement_document_to_dict(doc),
        "markdown_text": doc.consolidated_text or "",
        "title": doc.title or "",
    }


@app.post("/api/v2/projects/{project_id}/requirements/documents/parse", status_code=201)
async def parse_requirement_document(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
    file: UploadFile | None = None,
    role: str = Form(default="requirement"),
    requirement_document_id: int | None = Form(default=None),
    title: str | None = Form(default=None),
    release_code: str | None = Form(default=None),
):
    """上传主需求文档/补充附件：markitdown 转换、图片资产保存、chunk/向量化并返回解析预览。"""
    from uuid import UUID

    from reqradar.ingestion.requirement_docs import public_asset, requirement_document_max_bytes
    from reqradar.kernel.models import Project
    from services.api import requirement_workflow

    authz.require_project_access(user, project_id, write=True, action="解析需求文档")
    if not requirement_workflow.is_publish_v2_enabled():
        raise HTTPException(status_code=503, detail="需求发布新流程未启用")
    if file is None:
        raise HTTPException(status_code=400, detail="请上传需求文档")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    if not await session.get(Project, pid):
        raise HTTPException(status_code=404, detail="项目不存在")
    safe_filename = _sanitize_upload_filename(file.filename or "requirement")
    max_doc_bytes = min(
        requirement_document_max_bytes(),
        int(os.environ.get("DOCUMENT_UPLOAD_MAX_BYTES", str(20 * 1024 * 1024))),
    )
    content = await file.read(max_doc_bytes + 1)
    if len(content) > max_doc_bytes:
        raise HTTPException(
            status_code=413, detail=f"需求文档过大（上限 {max_doc_bytes // (1024 * 1024)}MB）"
        )
    ingestion_url = os.environ.get("INGESTION_SERVICE_URL", "http://localhost:8007")
    internal_key = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
    try:
        async with httpx.AsyncClient(timeout=180) as client:
            resp = await client.post(
                f"{ingestion_url}/internal/v2/ingest/document",
                data={
                    "project_id": project_id,
                    "role": role,
                    "return_markdown": "true",
                },
                files={
                    "file": (
                        safe_filename,
                        content,
                        file.content_type or "application/octet-stream",
                    )
                },
                headers={"X-Internal-API-Key": internal_key},
            )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"文档解析服务不可用: {exc}") from exc
    if resp.status_code >= 400:
        try:
            error_body = resp.json()
        except ValueError:
            error_body = {"detail": resp.text[:500]}
        detail = error_body.get("detail") if isinstance(error_body, dict) else resp.text[:500]
        raise HTTPException(status_code=resp.status_code, detail=detail)
    try:
        parsed_response = resp.json()
    except ValueError:
        parsed_response = {}
    ingested = parsed_response if isinstance(parsed_response, dict) else {}
    role_value = str(ingested.get("role") or role or "requirement").strip().lower()
    preview: dict[str, Any] = {
        "project_id": project_id,
        "role": role_value,
        "raw_context_id": ingested.get("raw_context_id"),
        "content_hash": ingested.get("content_hash"),
        "document_id": ingested.get("document_id"),
        "source_id": ingested.get("source_id"),
        "filename": safe_filename,
        "title": ingested.get("title") or Path(safe_filename).stem,
        "markdown_preview": ingested.get("markdown_preview") or "",
        "markdown_text": ingested.get("markdown_text") or "",
        "chunk_count": ingested.get("chunk_count"),
        "section_count": ingested.get("section_count"),
        "embedding_ids": ingested.get("embedding_ids") or [],
        "assets": [
            public_asset(asset)
            for asset in (ingested.get("assets") or [])
            if isinstance(asset, dict)
        ],
        "warnings": ingested.get("warnings") or [],
        "converted_uri": ingested.get("converted_uri"),
        "converter": ingested.get("converter"),
        "converter_version": ingested.get("converter_version"),
    }
    if role_value == "requirement":
        markdown_text = str(ingested.get("markdown_text") or "").strip()
        if not markdown_text:
            raise HTTPException(status_code=502, detail="文档解析未返回 Markdown 正文")
        doc_title = str(title or ingested.get("title") or Path(safe_filename).stem).strip()
        source_file = {
            "role": "requirement",
            "raw_context_id": ingested.get("raw_context_id"),
            "content_hash": ingested.get("content_hash"),
            "document_id": ingested.get("document_id"),
            "source_id": ingested.get("source_id"),
            "filename": safe_filename,
            "relative_path": safe_filename,
            "converted_uri": ingested.get("converted_uri"),
            "converter": ingested.get("converter"),
            "converter_version": ingested.get("converter_version"),
            "source_format": Path(safe_filename).suffix.lower().lstrip("."),
            "assets": [
                {
                    key: asset.get(key)
                    for key in (
                        "asset_id",
                        "filename",
                        "mime",
                        "size_bytes",
                        "sha256",
                        "extraction_status",
                    )
                    if isinstance(asset, dict) and asset.get(key) is not None
                }
                for asset in (ingested.get("assets") or [])
                if isinstance(asset, dict)
            ],
            "conversion_warnings": ingested.get("warnings") or [],
        }
        try:
            doc = await requirement_workflow.create_parsed_requirement_draft(
                session,
                project_id=pid,
                user=user,
                title=doc_title,
                content=markdown_text,
                source_file=source_file,
                requirement_document_id=requirement_document_id,
                release_code=release_code,
            )
            await session.commit()
        except HTTPException:
            raise
        except IntegrityError as exc:
            await session.rollback()
            raise HTTPException(status_code=409, detail="release_code 已存在") from exc
        await session.refresh(doc)
        preview["requirement_document_id"] = doc.id
        preview["title"] = doc.title or doc_title
        preview["document"] = requirement_workflow.requirement_document_to_dict(doc)
    return preview


@app.post("/api/v2/projects/{project_id}/requirements/publish", status_code=201)
async def publish_requirement(
    project_id: str,
    req: RequirementPublishRequest,
    session: DBSession,
    user: CurrentUser,
):
    """发布原始需求为 RequirementRelease/Requirement 节点（不自动挂资产/代码）。"""
    from uuid import UUID

    from services.api import requirement_workflow

    authz.require_project_access(user, project_id, write=True, action="发布需求")
    if not requirement_workflow.is_publish_v2_enabled():
        raise HTTPException(status_code=503, detail="需求发布新流程未启用")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    try:
        return await requirement_workflow.publish_requirement_for_project(
            session,
            project_id=pid,
            user=user,
            body=req.model_dump(),
            knowledge_detail_loader=knowledge_proxy.get_knowledge_detail,
        )
    except HTTPException:
        raise
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="需求发布版本冲突") from exc


@app.get("/api/v2/projects/{project_id}/documents/assets/{asset_id}")
async def get_requirement_document_asset(
    project_id: str,
    asset_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """鉴权访问需求文档图片资产。"""
    import re as _re
    from uuid import UUID

    from fastapi.responses import FileResponse

    from reqradar.ingestion.requirement_docs import default_l0_root, safe_storage_path
    from reqradar.kernel.models import RawContext

    authz.require_project_access(user, project_id, action="查看需求文档图片")
    if not _re.fullmatch(r"[a-f0-9]{24}", str(asset_id or "")):
        raise HTTPException(status_code=404, detail="图片资产不存在")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    rows = (
        await session.execute(
            select(RawContext.metadata_)
            .where(RawContext.project_id == pid, RawContext.type == "document")
            .order_by(RawContext.ingested_at.desc())
            .limit(500)
        )
    ).scalars().all()
    matched: dict[str, Any] | None = None
    for metadata in rows:
        if not isinstance(metadata, dict):
            continue
        assets = metadata.get("assets")
        if not isinstance(assets, list):
            continue
        for asset in assets:
            if isinstance(asset, dict) and str(asset.get("asset_id") or "") == asset_id:
                matched = asset
                break
        if matched is not None:
            break
    if matched is None:
        raise HTTPException(status_code=404, detail="图片资产不存在")
    storage_path = str(matched.get("storage_path") or "")
    try:
        resolved = safe_storage_path(default_l0_root(), storage_path)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="图片资产不存在") from exc
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="图片资产不存在")
    return FileResponse(
        path=str(resolved),
        media_type=str(matched.get("mime") or "application/octet-stream"),
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
    )


@app.get("/api/v2/projects/{project_id}/releases")
async def list_releases(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """列出项目的发布记录。"""
    from uuid import UUID

    from reqradar.kernel.models import RequirementRelease

    authz.require_project_access(user, project_id, action="查看发布记录")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc

    result = await session.execute(
        select(RequirementRelease)
        .where(RequirementRelease.project_id == pid)
        .order_by(RequirementRelease.version.desc())
    )
    rows = result.scalars().all()
    return {"items": [_release_to_dict(r) for r in rows]}


@app.post("/api/v2/releases", status_code=201)
async def create_release(
    req: CreateReleaseRequest,
    session: DBSession,
    user: CurrentUser,
):
    """创建发布记录（草稿状态）。"""
    from uuid import UUID

    from reqradar.kernel.enums import ReleaseStatus
    from reqradar.kernel.models import RequirementRelease

    user_id_raw = user.get("user_id") if user else None
    if not user_id_raw:
        raise HTTPException(status_code=401, detail="无法识别当前用户")

    authz.require_project_access(user, req.project_id, write=True, action="创建发布记录")
    try:
        pid = UUID(req.project_id)
        uid = UUID(str(user_id_raw))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的 project_id 或 user_id") from exc

    release = RequirementRelease(
        project_id=pid,
        user_id=uid,
        release_code=req.release_code,
        version=req.version,
        title=req.title,
        content=req.content,
        status=ReleaseStatus.DRAFT,
    )
    session.add(release)
    await session.commit()
    await session.refresh(release)
    return _release_to_dict(release)


# diff 路由必须在 /releases/{release_id} 之前注册，避免路径参数捕获
@app.get("/api/v2/releases/diff")
async def get_release_diff(
    session: DBSession,
    user: CurrentUser,
    from_release_id: int = Query(alias="from", description="起始 release ID"),
    to_release_id: int = Query(alias="to", description="目标 release ID"),
):
    """对比两个发布版本的内容差异。

    返回行级差异列表，标记新增(+)/删除(-)/不变( )。
    """
    from reqradar.kernel.models import RequirementRelease

    result = await session.execute(
        select(RequirementRelease).where(RequirementRelease.id == from_release_id)
    )
    from_release = result.scalar_one_or_none()
    result = await session.execute(
        select(RequirementRelease).where(RequirementRelease.id == to_release_id)
    )
    to_release = result.scalar_one_or_none()

    if not from_release or not to_release:
        raise HTTPException(status_code=404, detail="release 不存在")
    authz.require_project_access(user, str(from_release.project_id), action="对比发布版本")
    authz.require_project_access(user, str(to_release.project_id), action="对比发布版本")

    import difflib

    from_lines = from_release.content.splitlines()
    to_lines = to_release.content.splitlines()
    diff = list(
        difflib.unified_diff(
            from_lines,
            to_lines,
            fromfile=f"v{from_release.version}",
            tofile=f"v{to_release.version}",
            lineterm="",
        )
    )
    return {"diff": diff}


@app.post("/api/v2/releases/{release_id}/publish")
async def publish_release(
    release_id: int,
    session: DBSession,
    user: CurrentUser,
):
    """发布指定版本：状态转为 published。"""
    from reqradar.kernel.enums import ReleaseStatus
    from reqradar.kernel.models import RequirementRelease

    result = await session.execute(
        select(RequirementRelease).where(RequirementRelease.id == release_id)
    )
    release = result.scalar_one_or_none()
    if not release:
        raise HTTPException(status_code=404, detail="release 不存在")
    authz.require_project_access(user, str(release.project_id), write=True, action="发布版本")

    if release.status == ReleaseStatus.PUBLISHED:
        raise HTTPException(status_code=409, detail="该版本已发布")

    from services.api.requirement_archive import publish_requirement_release

    operation_id = await publish_requirement_release(session, release, user)
    await session.commit()
    await session.refresh(release)
    result = _release_to_dict(release)
    result["knowledge_sync_operation_id"] = operation_id
    return result


@app.get("/api/v2/releases/{release_id}/changelog")
async def get_release_changelog(
    release_id: int,
    session: DBSession,
    user: CurrentUser,
):
    """获取发布版本的变更日志。

    返回同项目下所有发布记录的摘要列表。
    """
    from reqradar.kernel.models import RequirementRelease

    result = await session.execute(
        select(RequirementRelease).where(RequirementRelease.id == release_id)
    )
    release = result.scalar_one_or_none()
    if not release:
        raise HTTPException(status_code=404, detail="release 不存在")
    authz.require_project_access(user, str(release.project_id), action="查看发布变更日志")

    result = await session.execute(
        select(RequirementRelease)
        .where(RequirementRelease.project_id == release.project_id)
        .order_by(RequirementRelease.version.asc())
    )
    rows = result.scalars().all()
    items = [
        {
            "version": str(r.version),
            "description": r.title or (r.content or "")[:100],
            "created_at": r.created_at.isoformat() if r.created_at else "",
        }
        for r in rows
    ]
    return {"items": items}


# ---------------------------------------------------------------------------
# 项目索引 / 画像 / 摄取路由
# ---------------------------------------------------------------------------


def _git_head_revision(repo_path: str) -> str | None:
    """读取仓库当前 HEAD commit；失败或无 git 时返回 None。"""
    try:
        result = subprocess.run(
            ["git", "-C", repo_path, "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception:  # noqa: BLE001
        return None
    revision = (result.stdout or "").strip()
    return revision if result.returncode == 0 and revision else None


@app.post("/api/v2/projects/{project_id}/index")
async def index_project(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """触发代码索引 — 按项目数据源逐源调用 ingestion-service 摄取代码和 Git 历史。"""
    import hashlib
    import json
    from uuid import UUID

    from reqradar.ingestion.sources import cleanup_source_tree, materialize_source
    from reqradar.kernel.models import Project

    authz.require_project_access(user, project_id, manage=True, action="索引项目")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    stmt = select(Project).where(Project.id == pid)
    result = await session.execute(stmt)
    project = result.scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")

    sources = await _ensure_default_project_source(session, project)
    active_sources = [src for src in sources if src.is_active]
    if not active_sources:
        raise HTTPException(
            status_code=400,
            detail="项目未配置启用的数据源，请先在项目数据源中配置至少一个仓库",
        )

    ingestion_url = os.environ.get("INGESTION_SERVICE_URL", "http://localhost:8007")
    internal_key = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")

    project.status = "indexing"
    await session.commit()

    indexing_errors: list[str] = []
    source_revisions: dict[str, str] = {}
    work_root = Path(os.environ.get("PROJECT_DATA_DIR", "/app/data")) / "projects" / project_id / "work"
    for source in active_sources:
        source_key = str(source.source_key)
        materialized = None
        source_ok = True
        try:
            location = await _validate_project_source_location(
                str(source.source_type), str(source.location or ""), project_id
            )
            if "://" in location:
                materialized = await asyncio.to_thread(
                    materialize_source,
                    source_key=source.source_key,
                    source_type=source.source_type,
                    location=location,
                    pinned_commit=source.pinned_commit,
                    branch=source.branch,
                    work_root=work_root,
                )
                repo_path = str(materialized["work_dir"])
                git_repo_path = materialized.get("git_repo_path")
            else:
                repo_path = location
                git_repo_path = (
                    repo_path
                    if repo_path and (Path(repo_path) / ".git").exists()
                    else None
                )
            if not repo_path or not Path(repo_path).exists():
                indexing_errors.append(f"{source_key}: 数据源路径不存在")
                continue
            code_payload: dict[str, object] = {
                "project_id": project_id,
                "repo_path": repo_path,
                "source_id": str(source.id) if source.id is not None else None,
                "path_prefix": source_key,
            }
            if source.include_patterns:
                code_payload["include_patterns"] = list(source.include_patterns)
            if source.exclude_patterns:
                code_payload["exclude_patterns"] = list(source.exclude_patterns)
            try:
                async with httpx.AsyncClient(timeout=300) as client:
                    resp = await client.post(
                        f"{ingestion_url}/internal/v2/ingest/code",
                        json=code_payload,
                        headers={"X-Internal-API-Key": internal_key},
                    )
                    if resp.status_code >= 400:
                        indexing_errors.append(f"{source_key}: 代码索引失败: {resp.text}")
                        source_ok = False
            except Exception as e:
                indexing_errors.append(f"{source_key}: ingestion 不可用: {e}")
                source_ok = False

            if source.index_git and git_repo_path:
                try:
                    async with httpx.AsyncClient(timeout=300) as client:
                        resp = await client.post(
                            f"{ingestion_url}/internal/v2/ingest/git",
                            json={
                                "project_id": project_id,
                                "repo_path": git_repo_path,
                                "source_id": str(source.id) if source.id is not None else None,
                            },
                            headers={"X-Internal-API-Key": internal_key},
                        )
                        if resp.status_code >= 400:
                            indexing_errors.append(f"{source_key}: Git 索引失败: {resp.text}")
                            source_ok = False
                except Exception as e:
                    indexing_errors.append(f"{source_key}: ingestion Git 不可用: {e}")
                    source_ok = False

            revision = (
                (materialized or {}).get("commit")
                or _git_head_revision(git_repo_path or repo_path)
                or project_profile.repo_content_revision(repo_path)
            )
            if source_ok:
                source.last_indexed_commit = revision
                source.last_indexed_at = datetime.now(UTC)
                if revision:
                    source_revisions[f"repo:{project_id}:{source_key}"] = str(revision)
        finally:
            if materialized is not None:
                await asyncio.to_thread(cleanup_source_tree, materialized)

    attempted_revision = None
    if len(source_revisions) == 1:
        attempted_revision = next(iter(source_revisions.values()))
    elif source_revisions:
        attempted_revision = hashlib.sha256(
            json.dumps(source_revisions, sort_keys=True).encode("utf-8")
        ).hexdigest()[:64]

    now = datetime.now(UTC)
    index_ok = not indexing_errors
    project.status = "ready" if index_ok or project.indexed_at else "failed"
    if index_ok:
        project.indexed_at = now
        project.indexed_revision = attempted_revision or project.indexed_revision
    project.index_metadata = {
        "status": "ready" if index_ok else "failed",
        "errors": indexing_errors[:20],
        "revision": attempted_revision,
        "source_revisions": source_revisions,
        "attempted_at": now.isoformat(),
    }
    await session.commit()
    await session.refresh(project)

    if index_ok and source_revisions:
        try:
            reconcile_result = await knowledge_proxy.reconcile_source_freshness(
                user, project_id, source_revisions
            )
            if not isinstance(reconcile_result, dict) or not reconcile_result.get("degraded"):
                try:
                    await knowledge_proxy.create_watermark(
                        user,
                        project_id,
                        {
                            "label": f"index:{(attempted_revision or '')[:40]}",
                            "source_revisions": source_revisions,
                            "indexed_revision": attempted_revision,
                        },
                    )
                except Exception as wm_exc:  # noqa: BLE001 - 水位失败不影响索引
                    logger.warning(
                        "index create cognition watermark failed: project=%s error=%s",
                        project_id,
                        wm_exc,
                    )
        except Exception as exc:  # noqa: BLE001 - best-effort，不影响索引结果
            logger.warning(
                "index reconcile source freshness failed: project=%s error=%s", project_id, exc
            )

    return {
        "project_id": project_id,
        "status": project.status,
        "indexed_at": project.indexed_at.isoformat() if project.indexed_at else None,
        "indexed_revision": project.indexed_revision,
        "errors": indexing_errors,
    }


@app.post("/api/v2/projects/{project_id}/requirements/import/preview")
async def preview_project_requirement_archive(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
    file: UploadFile | None = None,
):
    """预览需求归档 zip（Markdown/PDF/Office/HTML/TXT，不写库，返回文档与版本计划）。"""
    from uuid import UUID

    from services.api.requirement_archive import MAX_ARCHIVE_BYTES, preview_archive

    authz.require_project_access(user, project_id, manage=True, action="预览需求归档导入")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    if file is None:
        raise HTTPException(status_code=400, detail="请上传需求归档 zip 文件")
    data = await file.read(MAX_ARCHIVE_BYTES + 1)
    if len(data) > MAX_ARCHIVE_BYTES:
        raise HTTPException(status_code=413, detail="归档过大（上限 20MB）")
    try:
        return await preview_archive(session, pid, data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v2/projects/{project_id}/requirements/import", status_code=201)
async def import_project_requirement_archive(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
    file: UploadFile | None = None,
    publish: bool = Form(default=False),
):
    """导入需求归档 zip（经 L0 摄取/文档转换生成 RequirementDocument/Release，可立即发布投影）。"""
    from uuid import UUID

    from reqradar.kernel.models import RawContext
    from services.api.requirement_archive import (
        MAX_ARCHIVE_BYTES,
        archive_document_filename,
        import_archive,
    )

    authz.require_project_access(user, project_id, manage=True, action="导入需求归档")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    if file is None:
        raise HTTPException(status_code=400, detail="请上传需求归档 zip 文件")
    data = await file.read(MAX_ARCHIVE_BYTES + 1)
    if len(data) > MAX_ARCHIVE_BYTES:
        raise HTTPException(status_code=413, detail="归档过大（上限 20MB）")
    try:
        result = await import_archive(
            session, project_id=pid, user=user, data=data, publish=publish
        )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    source_revisions: dict[str, str] = {}
    for item in result.get("items") or []:
        content_hash = str(item.get("content_hash") or "")
        if not content_hash:
            continue
        raw_context_id = str(item.get("raw_context_id") or "")
        document_id = str(item.get("document_id") or "")
        stable_source_id = str(item.get("source_id") or (f"doc:{document_id}" if document_id else ""))
        if stable_source_id:
            source_revisions[stable_source_id] = content_hash
        if raw_context_id:
            source_revisions[f"doc:{raw_context_id}"] = content_hash
        release_code = str(item.get("release_code") or "")
        if release_code:
            safe_filename = str(
                item.get("archive_filename") or archive_document_filename(release_code)
            )
            rows = (
                await session.execute(
                    select(RawContext.id).where(
                        RawContext.project_id == pid,
                        RawContext.type == "document",
                        RawContext.original_filename == safe_filename,
                    )
                )
            ).scalars().all()
            for row_id in rows:
                source_revisions[f"doc:{row_id}"] = content_hash
    if source_revisions:
        try:
            await knowledge_proxy.reconcile_source_freshness(user, project_id, source_revisions)
        except Exception as reconcile_exc:  # noqa: BLE001 - best-effort
            logger.warning(
                "requirement archive reconcile freshness failed: project=%s error=%s",
                project_id,
                reconcile_exc,
            )
    return result


@app.post("/api/v2/projects/{project_id}/ingest")
async def ingest_document_to_project(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
    file: UploadFile | None = None,
):
    """上传需求文档并触发摄取。"""
    from uuid import UUID

    from reqradar.kernel.models import Project

    authz.require_project_access(user, project_id, manage=True, action="摄取文档")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    stmt = select(Project).where(Project.id == pid)
    result = await session.execute(stmt)
    project = result.scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")
    if file is None:
        raise HTTPException(status_code=400, detail="请上传文档文件")
    max_doc_bytes = int(os.environ.get("DOCUMENT_UPLOAD_MAX_BYTES", str(10 * 1024 * 1024)))
    content = await file.read(max_doc_bytes + 1)
    if len(content) > max_doc_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"文档过大（上限 {max_doc_bytes // (1024 * 1024)}MB）",
        )

    ingestion_url = os.environ.get("INGESTION_SERVICE_URL", "http://localhost:8007")
    internal_key = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
    safe_filename = _sanitize_upload_filename(file.filename or "document")

    # 转发文件到 ingestion-service
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                f"{ingestion_url}/internal/v2/ingest/document",
                data={"project_id": project_id},
                files={
                    "file": (
                        safe_filename,
                        content,
                        file.content_type or "application/octet-stream",
                    )
                },
                headers={"X-Internal-API-Key": internal_key},
            )
            if resp.status_code >= 400:
                raise HTTPException(
                    status_code=resp.status_code,
                    detail=f"文档摄取失败: {resp.text}",
                )
            data = resp.json()
            raw_context_id = str(data.get("raw_context_id") or "")
            content_hash = str(data.get("content_hash") or "")
            if content_hash:
                document_id = str(data.get("document_id") or f"{project_id}:{safe_filename}")
                stable_source_id = str(data.get("source_id") or f"doc:{document_id}")
                source_revisions: dict[str, str] = {stable_source_id: content_hash}
                if raw_context_id:
                    source_revisions[f"doc:{raw_context_id}"] = content_hash
                # 同一项目同名历史文档的 raw_context_id 作为 legacy 别名一并映射，
                # 使旧节点（仅记录旧 raw_context_id）也能正确判 stale。
                try:
                    from reqradar.kernel.models import RawContext

                    rows = (
                        await session.execute(
                            select(RawContext.id).where(
                                RawContext.project_id == pid,
                                RawContext.type == "document",
                                RawContext.original_filename == safe_filename,
                            )
                        )
                    ).scalars().all()
                    for row_id in rows:
                        source_revisions[f"doc:{row_id}"] = content_hash
                except Exception as lookup_exc:  # noqa: BLE001 - 别名查询失败不阻断上传
                    logger.warning(
                        "document ingest legacy raw_context lookup failed: project=%s error=%s",
                        project_id,
                        lookup_exc,
                    )
                try:
                    await knowledge_proxy.reconcile_source_freshness(
                        user, project_id, source_revisions
                    )
                except Exception as reconcile_exc:  # noqa: BLE001 - best-effort
                    logger.warning(
                        "document ingest reconcile freshness failed: project=%s error=%s",
                        project_id,
                        reconcile_exc,
                    )
            return data
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"文档摄取失败: {e}") from e


@app.get("/api/v2/projects/{project_id}/profile")
async def get_project_profile(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """获取项目画像。"""
    from uuid import UUID

    from reqradar.kernel.models import Project

    authz.require_project_access(user, project_id, action="查看项目画像")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    stmt = select(Project).where(Project.id == pid)
    result = await session.execute(stmt)
    project = result.scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")

    return await project_profile.compose_project_profile(session, user, project)


async def _scan_and_persist_profile(session, user, project_id: str):
    """扫描项目仓库并持久化扫描产物（profile_data 唯一写入路径）。"""
    from uuid import UUID

    from reqradar.kernel.models import Project

    authz.require_project_access(user, project_id, manage=True, action="扫描项目画像")
    try:
        pid = UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    stmt = select(Project).where(Project.id == pid)
    project = (await session.execute(stmt)).scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")
    scan = project_profile.scan_repository(project)
    await session.commit()
    warnings = list((scan.get("scan_meta") or {}).get("warnings") or [])
    return project, scan, warnings


@app.post("/api/v2/projects/{project_id}/profile/scan")
async def scan_project_profile(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """扫描项目仓库生成画像基础数据（profile_data v2 契约）。"""
    _, scan, warnings = await _scan_and_persist_profile(session, user, project_id)
    return {
        "project_id": project_id,
        "scan": scan,
        "scan_meta": scan.get("scan_meta"),
        "warnings": warnings,
    }


@app.post("/api/v2/projects/{project_id}/profile/rebuild")
async def rebuild_project_profile(
    project_id: str,
    session: DBSession,
    user: CurrentUser,
):
    """deprecated: 兼容旧调用，委托 /profile/scan 同一扫描路径。"""
    _, scan, warnings = await _scan_and_persist_profile(session, user, project_id)
    return {
        "project_id": project_id,
        "scan": scan,
        "profile_data": scan,
        "scan_meta": scan.get("scan_meta"),
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# ── MCP 管理路由（代理到 integration-service）
# ---------------------------------------------------------------------------


@app.post("/api/v2/mcp/keys", status_code=201)
async def api_create_mcp_key(
    request: Request,
    user: CurrentUser,
):
    """创建 MCP 访问密钥（绑定当前用户身份与目标项目）。"""
    jwt = _extract_jwt(request)
    body = await request.json()
    project_id = str(body.get("project_id") or "").strip()
    if not project_id:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "PROJECT_ID_REQUIRED", "message": "project_id 必填"}},
        )
    project_role = authz.require_project_access(user, project_id, write=True, action="创建 MCP Key")
    is_admin = authz.is_admin_user(user)
    role = str(body.get("role") or "dev").strip().lower()
    if role not in {"admin", "pm", "dev"}:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_ROLE", "message": "role 必须为 admin/pm/dev"}},
        )
    if role == "admin" and not is_admin:
        raise HTTPException(
            status_code=403,
            detail={"error": {"code": "FORBIDDEN", "message": "仅管理员可创建 admin 角色 MCP Key"}},
        )
    if not is_admin and role == "pm" and project_role not in authz.MANAGE_ROLES:
        raise HTTPException(
            status_code=403,
            detail={
                "error": {
                    "code": "FORBIDDEN",
                    "message": "仅项目管理员/PM 可创建 pm 角色 MCP Key",
                }
            },
        )
    scopes_raw = body.get("scopes")
    scopes = (
        [str(s).strip().lower() for s in scopes_raw] if isinstance(scopes_raw, list) else ["read"]
    )
    scopes = list(dict.fromkeys(s for s in scopes if s))
    if not scopes:
        scopes = ["read"]
    invalid_scopes = sorted(set(scopes) - {"read", "write", "admin"})
    if invalid_scopes:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_SCOPES",
                    "message": f"非法 scope: {invalid_scopes}（允许 read/write/admin）",
                }
            },
        )
    if "admin" in scopes and role != "admin":
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_SCOPE_ROLE",
                    "message": "admin scope 仅允许与 admin 角色同时使用",
                }
            },
        )
    try:
        return await service_client.create_mcp_key(
            name=body.get("name", ""),
            scopes=scopes,
            jwt=jwt,
            project_id=project_id,
            user_id=str(user.get("user_id") or user.get("username") or ""),
            role=role,
        )
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/mcp/keys")
async def api_list_mcp_keys(
    request: Request,
    user: CurrentUser,
):
    """列出所有 MCP 密钥（仅管理员）。"""
    _require_admin_user(user)
    jwt = _extract_jwt(request)
    try:
        return await service_client.list_mcp_keys(jwt=jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.post("/api/v2/mcp/keys/{key_id}/revoke")
async def api_revoke_mcp_key(
    key_id: str,
    request: Request,
    user: CurrentUser,
):
    """撤销 MCP 密钥（管理员或 Key 所属用户/项目管理员）。"""
    jwt = _extract_jwt(request)
    if not authz.is_admin_user(user):
        try:
            keys_data = await service_client.list_mcp_keys(jwt=jwt)
        except httpx.HTTPStatusError as exc:
            raise await _proxy_error(exc) from exc
        key_row = next(
            (k for k in (keys_data.get("keys") or []) if str(k.get("key_id")) == key_id),
            None,
        )
        if key_row is None:
            raise HTTPException(
                status_code=404,
                detail={"error": {"code": "KEY_NOT_FOUND", "message": "密钥不存在"}},
            )
        owner_id = str(key_row.get("user_id") or "")
        is_owner = owner_id and owner_id == str(user.get("user_id") or "")
        if not is_owner:
            key_project = str(key_row.get("project_id") or "")
            if not key_project:
                raise HTTPException(
                    status_code=403,
                    detail={"error": {"code": "FORBIDDEN", "message": "无权撤销该密钥"}},
                )
            authz.require_project_access(user, key_project, manage=True, action="撤销该密钥")
    try:
        return await service_client.revoke_mcp_key(key_id, jwt=jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/mcp/audit")
async def api_get_mcp_audit(
    request: Request,
    user: CurrentUser,
    tool_name: str | None = Query(default=None, description="按工具名过滤"),
    key_id: str | None = Query(default=None, description="按密钥 ID 过滤"),
    outcome: str | None = Query(default=None, description="按结果过滤：success/degraded/error"),
    status: str | None = Query(default=None, description="兼容状态过滤：success/failed"),
    request_id: str | None = Query(default=None, description="按 request_id 过滤"),
    q: str | None = Query(default=None, description="关键词搜索"),
    since: str | None = Query(default=None, description="起始时间 ISO8601"),
    until: str | None = Query(default=None, description="结束时间 ISO8601"),
    limit: int = Query(default=100, ge=1, le=500, description="返回条数上限"),
    offset: int = Query(default=0, ge=0, description="偏移量"),
):
    """查询 MCP 审计日志（仅管理员）。"""
    _require_admin_user(user)
    jwt = _extract_jwt(request)
    try:
        return await service_client.get_mcp_audit(
            tool_name=tool_name,
            key_id=key_id,
            outcome=outcome,
            status=status,
            request_id=request_id,
            q=q,
            since=since,
            until=until,
            limit=limit,
            offset=offset,
            jwt=jwt,
        )
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/mcp/config")
async def api_get_mcp_config(
    request: Request,
    user: CurrentUser,
):
    """查询 MCP 运行时配置（仅管理员）。"""
    _require_admin_user(user)
    jwt = _extract_jwt(request)
    try:
        return await service_client.get_mcp_config(jwt=jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.post("/api/v2/mcp/keys/{key_id}/rotate", status_code=201)
async def api_rotate_mcp_key(
    key_id: str,
    request: Request,
    user: CurrentUser,
):
    """轮换 MCP 密钥（管理员或 Key 所属用户/项目管理员）。"""
    jwt = _extract_jwt(request)
    if not authz.is_admin_user(user):
        try:
            keys_data = await service_client.list_mcp_keys(jwt=jwt)
        except httpx.HTTPStatusError as exc:
            raise await _proxy_error(exc) from exc
        key_row = next(
            (k for k in (keys_data.get("keys") or []) if str(k.get("key_id")) == key_id),
            None,
        )
        if key_row is None:
            raise HTTPException(
                status_code=404,
                detail={"error": {"code": "KEY_NOT_FOUND", "message": "密钥不存在"}},
            )
        owner_id = str(key_row.get("user_id") or "")
        is_owner = owner_id and owner_id == str(user.get("user_id") or "")
        if not is_owner:
            key_project = str(key_row.get("project_id") or "")
            if not key_project:
                raise HTTPException(
                    status_code=403,
                    detail={"error": {"code": "FORBIDDEN", "message": "无权轮换该密钥"}},
                )
            authz.require_project_access(user, key_project, manage=True, action="轮换该密钥")
    try:
        return await service_client.rotate_mcp_key(key_id, jwt=jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/mcp/tools")
async def api_get_mcp_tools(
    request: Request,
    user: CurrentUser,
):
    """查询 MCP 工具目录（仅管理员）。"""
    _require_admin_user(user)
    jwt = _extract_jwt(request)
    try:
        return await service_client.get_mcp_tools(jwt=jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


def _validate_monitor_window(window: str) -> str:
    if window not in {"1h", "6h", "24h"}:
        raise HTTPException(status_code=400, detail="window 必须为 1h/6h/24h")
    return window


@app.get("/api/v2/mcp/monitor/overview")
async def api_get_mcp_monitor_overview(
    request: Request,
    user: CurrentUser,
    window: str = Query(default="1h"),
):
    """查询 MCP 概览监控（仅管理员）。"""
    _require_admin_user(user)
    _validate_monitor_window(window)
    jwt = _extract_jwt(request)
    try:
        return await service_client.get_mcp_monitor_overview(window=window, jwt=jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/mcp/monitor/search-performance")
async def api_get_mcp_monitor_search_performance(
    request: Request,
    user: CurrentUser,
    window: str = Query(default="1h"),
    slow_limit: int = Query(default=20, ge=1, le=50),
):
    """查询 MCP 检索性能统计（仅管理员）。"""
    _require_admin_user(user)
    _validate_monitor_window(window)
    jwt = _extract_jwt(request)
    try:
        return await service_client.get_mcp_monitor_search_performance(
            window=window, slow_limit=slow_limit, jwt=jwt
        )
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.get("/api/v2/mcp/monitor/recent")
async def api_get_mcp_monitor_recent(
    request: Request,
    user: CurrentUser,
    limit: int = Query(default=20, ge=1, le=100),
):
    """查询最近 MCP 调用流水（仅管理员）。"""
    _require_admin_user(user)
    jwt = _extract_jwt(request)
    try:
        return await service_client.get_mcp_monitor_recent(limit=limit, jwt=jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


@app.post("/api/v2/mcp/restart")
async def api_restart_mcp_server(
    request: Request,
    user: CurrentUser,
):
    """重启 MCP Server（仅管理员）。"""
    _require_admin_user(user)
    jwt = _extract_jwt(request)
    try:
        return await service_client.restart_mcp_server(jwt=jwt)
    except httpx.HTTPStatusError as exc:
        raise await _proxy_error(exc) from exc


# ---------------------------------------------------------------------------
# Settings 路由
# ---------------------------------------------------------------------------


class BasicSettings(BaseModel):
    """基础配置。"""

    system_name: str = Field(default="ReqRadar", min_length=1, max_length=100)
    data_path: str = Field(default="/app/data", min_length=1, max_length=500)
    log_level: str = Field(default="INFO", pattern="^(DEBUG|INFO|WARNING|ERROR)$")
    max_concurrency: int = Field(default=4, ge=1, le=32)
    auto_save_interval: int = Field(default=300, ge=0)


class LlmSettings(BaseModel):
    """LLM 配置（api_key 仅用于测试连接，不持久化明文）。"""

    provider: str = Field(default="custom", max_length=32)
    model: str = Field(default="", max_length=100)
    base_url: str = Field(default="", max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    temperature: float = Field(default=0.7, ge=0, le=2)
    max_tokens: int = Field(default=4096, ge=1, le=131072)


class AuditSettings(BaseModel):
    """审计配置。"""

    retention_days: int = Field(default=30, ge=1, le=3650)


class UpdateSettingsRequest(BaseModel):
    """更新系统设置请求（按分区局部更新）。"""

    basic: BasicSettings | None = None
    llm: LlmSettings | None = None
    audit: AuditSettings | None = None


_SETTINGS_META: dict[str, tuple[str, str]] = {
    "basic.system_name": ("ReqRadar", "系统名称"),
    "basic.data_path": ("/app/data", "数据存储路径"),
    "basic.log_level": ("INFO", "日志级别"),
    "basic.max_concurrency": ("4", "最大并发数"),
    "basic.auto_save_interval": ("300", "自动保存间隔（秒）"),
    "llm.provider": ("custom", "LLM 提供商"),
    "llm.model": ("", "LLM 模型"),
    "llm.base_url": ("", "LLM API Base URL"),
    "llm.temperature": ("0.7", "LLM Temperature"),
    "llm.max_tokens": ("4096", "LLM Max Tokens"),
    "audit.retention_days": ("30", "审计日志保留天数"),
}


def _settings_default(key: str) -> str:
    """返回配置默认值（LLM 模型/地址/采样参数默认取环境变量真实配置）。"""
    if key == "llm.model":
        return os.environ.get("LLM_MODEL", "")
    if key == "llm.base_url":
        return os.environ.get("LLM_BASE_URL", "")
    if key == "llm.temperature":
        return os.environ.get("LLM_TEMPERATURE", "0.7")
    if key == "llm.max_tokens":
        return os.environ.get("LLM_MAX_TOKENS", "4096")
    return _SETTINGS_META.get(key, ("", ""))[0]


def _infer_llm_provider(base_url: str) -> str:
    base = base_url.lower()
    if "openai.com" in base:
        return "openai"
    if "anthropic" in base:
        return "anthropic"
    if "azure" in base:
        return "azure"
    return "custom"


async def _build_settings_response(session: AsyncSession, jwt: str | None) -> dict:
    """读取 DB 配置 + 环境变量 + MCP 实时状态，构造设置页响应。"""
    from reqradar.kernel.models import SystemConfig

    rows = (await session.execute(select(SystemConfig))).scalars().all()
    stored = {row.config_key: row.config_value for row in rows}

    def get(key: str) -> str:
        return stored.get(key, _settings_default(key))

    def get_int(key: str, fallback: int) -> int:
        try:
            return int(float(get(key)))
        except (TypeError, ValueError):
            return fallback

    def get_float(key: str, fallback: float) -> float:
        try:
            return float(get(key))
        except (TypeError, ValueError):
            return fallback

    base_url = get("llm.base_url")
    provider = stored.get("llm.provider") or _infer_llm_provider(base_url)

    # MCP 实时状态：调用 integration-service，失败时如实标记不可用
    mcp_status: dict
    try:
        cfg = await service_client.get_mcp_config(jwt=jwt)
        mcp_status = {
            "available": True,
            "mcp_running": bool(cfg.get("mcp_running")),
            "mcp_host": cfg.get("mcp_host"),
            "mcp_port": cfg.get("mcp_port"),
            "mcp_path": cfg.get("mcp_path"),
            "transport": cfg.get("transport"),
            "key_count": cfg.get("key_count", 0),
        }
    except Exception as exc:
        logger.warning("读取 MCP 运行状态失败: %s", exc)
        mcp_status = {
            "available": False,
            "mcp_running": False,
            "mcp_host": None,
            "mcp_port": None,
            "mcp_path": None,
            "transport": None,
            "key_count": 0,
            "error": "无法连接 MCP 服务",
        }

    return {
        "basic": {
            "system_name": get("basic.system_name"),
            "data_path": get("basic.data_path"),
            "log_level": get("basic.log_level"),
            "max_concurrency": get_int("basic.max_concurrency", 4),
            "auto_save_interval": get_int("basic.auto_save_interval", 300),
        },
        "llm": {
            "provider": provider,
            "model": get("llm.model"),
            "base_url": base_url,
            "temperature": get_float("llm.temperature", 0.7),
            "max_tokens": get_int("llm.max_tokens", 4096),
            "api_key_configured": bool(os.environ.get("LLM_API_KEY", "")),
            "api_key_source": "env",
        },
        "audit": {
            "retention_days": get_int("audit.retention_days", 30),
        },
        "mcp": mcp_status,
    }


@app.get("/api/v2/settings")
async def get_settings(
    request: Request,
    session: DBSession,
    user: CurrentUser,
):
    """读取系统设置（仅管理员）。"""
    _require_admin_user(user)
    return await _build_settings_response(session, _extract_jwt(request))


@app.put("/api/v2/settings")
async def update_settings(
    req: UpdateSettingsRequest,
    request: Request,
    session: DBSession,
    user: CurrentUser,
):
    """保存系统设置到 system_configs 表（仅管理员；重启后仍生效）。"""
    from reqradar.kernel.models import SystemConfig

    _require_admin_user(user)
    updates: dict[str, object] = {}
    if req.basic is not None:
        for key, value in req.basic.model_dump().items():
            updates[f"basic.{key}"] = value
    if req.llm is not None:
        payload = req.llm.model_dump()
        # API Key 仅用于测试连接，不落库；其他字段持久化
        payload.pop("api_key", None)
        base_url_value = str(payload.get("base_url") or "").strip()
        if base_url_value:
            payload["base_url"] = await _validate_remote_url(base_url_value, label="LLM Base URL")
        for key, value in payload.items():
            updates[f"llm.{key}"] = value
    if req.audit is not None:
        updates["audit.retention_days"] = req.audit.retention_days

    now = datetime.now(UTC)
    for config_key, value in updates.items():
        value_type = (
            "int"
            if isinstance(value, bool) is False and isinstance(value, int)
            else "float"
            if isinstance(value, float)
            else "string"
        )
        str_value = str(value)
        description = _SETTINGS_META.get(config_key, ("", config_key))[1]
        row = (
            await session.execute(select(SystemConfig).where(SystemConfig.config_key == config_key))
        ).scalar_one_or_none()
        if row is None:
            session.add(
                SystemConfig(
                    config_key=config_key,
                    config_value=str_value,
                    value_type=value_type,
                    description=description,
                )
            )
        else:
            row.config_value = str_value
            row.value_type = value_type
            row.description = description
            row.updated_at = now

    await session.commit()
    if req.llm is not None:
        reload_result = await service_client.reload_llm_config(_extract_jwt(request))
        logger.info("LLM 运行时配置热更新结果: %s", reload_result)
    return await _build_settings_response(session, _extract_jwt(request))


class TestLlmConnectionRequest(BaseModel):
    """测试 LLM 连接请求。"""

    provider: str = Field(default="custom", description="LLM 提供商: openai/anthropic/azure/custom")
    base_url: str = Field(default="", description="API 基础 URL，如 https://api.openai.com/v1")
    api_key: str = Field(default="", description="API Key（留空时回退环境变量 LLM_API_KEY）")
    model: str = Field(default="", description="模型名，如 gpt-4")


@app.post("/api/v2/settings/llm/test")
async def test_llm_connection(
    req: TestLlmConnectionRequest,
    user: CurrentUser,
):
    """测试 LLM 服务连通性 — 向 base_url 发送一个简单的 chat completions 请求。

    使用 OpenAI 兼容协议（POST {base_url}/chat/completions），
    覆盖 openai/azure/custom 等兼容场景；Anthropic 等非兼容协议需用户自行配置代理。
    仅管理员可调用；环境变量 LLM_API_KEY 只能发送到当前配置的 LLM_BASE_URL。
    """
    _require_admin_user(user)
    configured_base = os.environ.get("LLM_BASE_URL", "").strip()
    configured_key = os.environ.get("LLM_API_KEY", "").strip()
    requested_base = (req.base_url or configured_base).strip()
    model = (req.model or os.environ.get("LLM_MODEL", "")).strip()
    if not requested_base or not model:
        return {"ok": False, "message": "请先填写 Base URL 和模型名"}
    api_key = (req.api_key or "").strip()
    if not api_key:
        if not configured_key:
            return {"ok": False, "message": "未配置 API Key，请填写或配置环境变量 LLM_API_KEY"}
        if not configured_base or requested_base.rstrip("/") != configured_base.rstrip("/"):
            return {
                "ok": False,
                "message": "使用环境变量 API Key 时仅允许测试当前配置的 Base URL，请显式填写 API Key",
            }
        api_key = configured_key

    base_url = await _validate_remote_url(requested_base, label="LLM Base URL")
    # 拼接 chat completions 端点（避免重复斜杠）
    base = base_url.rstrip("/")
    url = f"{base}/chat/completions"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, object] = {
        "model": model,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 32,
    }
    reasoning_effort = os.environ.get("LLM_REASONING_EFFORT", "").strip()
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort

    start = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=10.0) as http_client:
            resp = await http_client.post(url, json=payload, headers=headers)
    except httpx.TimeoutException:
        return {"ok": False, "message": "连接超时"}
    except httpx.ConnectError:
        return {"ok": False, "message": "无法连接到目标服务"}
    except httpx.HTTPError as exc:
        logger.warning("LLM 连接测试失败: url=%s, error=%s", url, exc)
        return {"ok": False, "message": f"连接失败: {exc}"}

    latency_ms = int((time.perf_counter() - start) * 1000)

    # 401/403 视为认证失败
    if resp.status_code in (401, 403):
        return {"ok": False, "message": "API Key 无效"}

    # 其他 4xx/5xx：提取下游错误信息（截断防止过长）
    if resp.status_code >= 400:
        try:
            err_body = resp.json()
            err_msg = err_body.get("error", {}).get("message", "") or resp.text
        except Exception:
            err_msg = resp.text
        return {"ok": False, "message": f"下游返回 {resp.status_code}: {err_msg[:200]}"}

    return {"ok": True, "message": "连接成功", "latency_ms": latency_ms}
