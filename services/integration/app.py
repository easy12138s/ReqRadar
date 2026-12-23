"""Integration Service — MCP 协议网关 + 密钥管理 + 审计日志。"""

from __future__ import annotations

import logging
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from reqradar.kernel.observability import (
    configure_service_logging,
    observe_request,
)
from services.integration.client import ServiceClient
from services.integration.mcp_audit import AuditLog
from services.integration.mcp_keys import KeyManager
from services.integration.mcp_server import MCPServerManager
from services.integration.mcp_tools import register_tools

logger = logging.getLogger(__name__)

INTERNAL_API_KEY = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
MCP_HOST = os.environ.get("MCP_HOST", "0.0.0.0")
MCP_PORT = int(os.environ.get("MCP_PORT", "9000"))
MCP_PATH = os.environ.get("MCP_PATH", "/mcp")

_service_client = ServiceClient()
_key_manager = KeyManager()
_audit_log = AuditLog()
_mcp_manager = MCPServerManager()
_start_time: float = 0.0


# ---------------------------------------------------------------------------
# Pydantic 请求/响应模型
# ---------------------------------------------------------------------------


class CreateKeyRequest(BaseModel):
    """创建 MCP 密钥请求（绑定 user/project/role/scope）。"""

    name: str = Field(description="密钥名称")
    scopes: list[str] | None = Field(default=None, description="权限范围")
    project_id: str = Field(min_length=1, description="绑定项目 ID")
    user_id: str | None = Field(default=None, description="绑定用户 ID")
    role: str = Field(default="dev", description="绑定角色: admin/pm/dev")


class CreateKeyResponse(BaseModel):
    """创建 MCP 密钥响应。"""

    key_id: str = Field(description="密钥 ID")
    raw_key: str = Field(description="原始密钥（仅此处可见）")
    name: str = Field(description="密钥名称")
    key_prefix: str = Field(default="", description="密钥前缀")
    scopes: list[str] = Field(description="权限范围")
    status: str = Field(default="active", description="密钥状态")
    is_active: bool = Field(default=True, description="是否活跃")
    user_id: str | None = Field(default=None, description="绑定用户 ID")
    project_id: str | None = Field(default=None, description="绑定项目 ID")
    role: str = Field(default="dev", description="绑定角色")
    created_at: str = Field(default="", description="创建时间")
    revoked_at: str | None = Field(default=None, description="撤销时间")


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------


def _ensure_sqlite_mcp_schema(sync_engine) -> None:
    """开发/测试 SQLite 兼容：补齐 MCP 表/新增列（生产 PG 由 Alembic 管理）。"""
    from sqlalchemy import inspect, text

    if sync_engine.dialect.name != "sqlite":
        return
    from reqradar.kernel.models import MCPAccessKey, MCPToolCall

    inspector = inspect(sync_engine)
    if not inspector.has_table("mcp_access_keys"):
        MCPAccessKey.__table__.create(sync_engine, checkfirst=True)
    if not inspector.has_table("mcp_tool_calls"):
        MCPToolCall.__table__.create(sync_engine, checkfirst=True)
    inspector = inspect(sync_engine)
    key_cols = {c["name"] for c in inspector.get_columns("mcp_access_keys")}
    call_cols = {c["name"] for c in inspector.get_columns("mcp_tool_calls")}
    with sync_engine.begin() as conn:
        if "project_id" not in key_cols:
            conn.execute(text("ALTER TABLE mcp_access_keys ADD COLUMN project_id CHAR(36)"))
        if "role" not in key_cols:
            conn.execute(
                text(
                    "ALTER TABLE mcp_access_keys ADD COLUMN role VARCHAR(16) DEFAULT 'dev' NOT NULL"
                )
            )
        if "request_id" not in call_cols:
            conn.execute(text("ALTER TABLE mcp_tool_calls ADD COLUMN request_id VARCHAR(64)"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _start_time
    _start_time = time.time()
    configure_service_logging("integration-service")
    # 初始化同步 DB 会话工厂
    database_url = os.environ.get("DATABASE_URL", "sqlite:///./reqradar_dev.db")
    sync_url = database_url.replace("+asyncpg", "").replace("+aiosqlite", "")
    sync_engine = create_engine(sync_url)
    _ensure_sqlite_mcp_schema(sync_engine)
    app.state.sync_db_session_factory = sessionmaker(sync_engine)
    _key_manager.set_session_factory(app.state.sync_db_session_factory)
    _audit_log.set_session_factory(app.state.sync_db_session_factory)
    # 从 PG 加载已存在的 active 密钥到内存缓存
    _key_manager.load_from_pg()
    logger.info("Integration Service 启动")
    mcp = _mcp_manager.create_server(key_manager=_key_manager)
    if mcp is not None:
        register_tools(mcp, _service_client, _audit_log, _key_manager)
        await _mcp_manager.start(host=MCP_HOST, port=int(MCP_PORT))
    yield
    await _mcp_manager.stop()
    _audit_log.close()
    await _service_client.close()
    logger.info("Integration Service 关闭")


app = FastAPI(
    title="ReqRadar Integration Service (MCP)",
    version="2.0.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# 中间件 — 内部 API Key 校验
# ---------------------------------------------------------------------------


@app.middleware("http")
async def verify_internal_api_key(request, call_next):
    """校验入站请求的 X-Internal-API-Key 头。"""
    if request.url.path in ("/health", "/metrics", "/docs", "/openapi.json", "/redoc"):
        return await call_next(request)
    api_key = request.headers.get("X-Internal-API-Key", "")
    if api_key != INTERNAL_API_KEY:
        from starlette.responses import JSONResponse

        return JSONResponse(
            status_code=401,
            content={"error": {"code": "UNAUTHORIZED", "message": "Invalid Internal API Key"}},
        )
    return await call_next(request)


@app.middleware("http")
async def request_context_middleware(request, call_next):
    return await observe_request(request, call_next, service="integration-service")


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@app.get("/health")
async def health():
    """本地健康检查。"""
    return {
        "status": "ok",
        "service": "integration",
        "mcp_running": _mcp_manager.is_running,
        "auth_enabled": _mcp_manager.auth_enabled,
        "uptime_seconds": int(time.time() - _start_time),
    }


@app.get("/metrics")
async def metrics():
    """Prometheus 指标（MCP 调用/耗时等；内网可达）。"""
    try:
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
        from starlette.responses import Response

        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
    except Exception:  # noqa: BLE001
        from starlette.responses import PlainTextResponse

        return PlainTextResponse("", media_type="text/plain")


# ---------------------------------------------------------------------------
# MCP 密钥管理
# ---------------------------------------------------------------------------


@app.post("/internal/v2/mcp/keys", status_code=201)
async def create_mcp_key(req: CreateKeyRequest):
    """创建 MCP 访问密钥（绑定 user_id/project_id/role/scopes）。"""
    from uuid import UUID

    try:
        UUID(req.project_id)
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {"code": "INVALID_PROJECT_ID", "message": "project_id 必须为合法 UUID"}
            },
        ) from exc
    from services.integration.mcp_keys import normalize_mcp_role

    role = normalize_mcp_role(req.role)
    scopes_raw = req.scopes if req.scopes is not None else ["read"]
    scopes = list(dict.fromkeys(str(s).strip().lower() for s in scopes_raw if str(s).strip()))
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
    raw_key, ak = _key_manager.generate_key(
        req.name,
        scopes,
        user_id=req.user_id,
        project_id=req.project_id,
        role=role,
    )
    return CreateKeyResponse(
        key_id=ak.key_id,
        raw_key=raw_key,
        name=ak.name,
        key_prefix=ak.key_prefix,
        scopes=ak.scopes,
        status=ak.status,
        is_active=ak.status == "active",
        user_id=ak.user_id,
        project_id=ak.project_id,
        role=ak.role,
        created_at=ak.created_at.isoformat(),
        revoked_at=ak.revoked_at.isoformat() if ak.revoked_at else None,
    )


@app.get("/internal/v2/mcp/keys")
async def list_mcp_keys():
    """列出所有 MCP 密钥。"""
    keys = _key_manager.list_keys()
    return {"keys": keys, "total": len(keys)}


@app.post("/internal/v2/mcp/keys/{key_id}/revoke")
async def revoke_mcp_key(key_id: str):
    """撤销 MCP 密钥。"""
    if not _key_manager.revoke_key(key_id):
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "KEY_NOT_FOUND", "message": f"密钥不存在或已撤销: {key_id}"}},
        )
    return {"revoked": True, "key_id": key_id}


# ---------------------------------------------------------------------------
# MCP 审计日志
# ---------------------------------------------------------------------------


@app.get("/internal/v2/mcp/audit")
async def get_mcp_audit(tool_name: str | None = None, key_id: str | None = None, limit: int = 100):
    """查询 MCP 审计日志。"""
    entries = _audit_log.query(tool_name=tool_name, key_id=key_id, limit=limit)
    return {"entries": entries, "total": len(entries)}


@app.post("/internal/v2/mcp/audit/cleanup")
async def cleanup_mcp_audit():
    """清理审计日志。"""
    removed = _audit_log.cleanup()
    return {"removed": removed}


# ---------------------------------------------------------------------------
# MCP 配置
# ---------------------------------------------------------------------------


@app.get("/internal/v2/mcp/config")
async def get_mcp_config():
    """查询 MCP 运行时配置（真实状态来自 MCPServerManager）。"""
    return {
        "mcp_running": _mcp_manager.is_running,
        "auth_enabled": _mcp_manager.auth_enabled,
        "mcp_host": MCP_HOST,
        "mcp_port": MCP_PORT,
        "mcp_path": MCP_PATH,
        "transport": "streamable-http",
        "key_count": len(_key_manager.list_keys()),
    }


@app.post("/internal/v2/mcp/restart")
async def restart_mcp_server():
    """重启 MCP Server（停止后台任务后重新启动）。"""
    if _mcp_manager._mcp is None:
        raise HTTPException(
            status_code=503,
            detail={"error": {"code": "MCP_UNAVAILABLE", "message": "MCP Server 未初始化"}},
        )
    await _mcp_manager.stop()
    started = await _mcp_manager.start(host=MCP_HOST, port=int(MCP_PORT))
    return {
        "restarted": bool(started) and _mcp_manager.is_running,
        "mcp_running": _mcp_manager.is_running,
    }
