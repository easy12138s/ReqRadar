"""BFF 分析 v1.3 薄代理路由：鉴权 → 签名 principal → 转发 cognitive-rt。"""

from __future__ import annotations

import os
from typing import Any
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from reqradar.cognitive_rt.domain.principal import sign_principal
from services.api import authz


class AnalysisSessionCreate(BaseModel):
    project_id: str
    title: str | None = None
    requirement_text: str = ""
    input_snapshot: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    source_session_id: str | None = None
    source_artifact_revision_id: str | None = None
    initial_cognition_version: int | None = None


def _role_list(user: dict[str, Any], project_id: str) -> tuple[list[str], bool]:
    if authz.is_admin_user(user):
        return ["admin"], True
    role = authz.project_role(user, project_id) or "viewer"
    return [role], False


def _headers(user: dict[str, Any], project_id: str, *, method: str, path: str, idempotency_key: str | None = None) -> dict[str, str]:
    roles, is_admin = _role_list(user, project_id)
    headers = sign_principal(
        user_id=str(user.get("user_id") or "anonymous"),
        project_id=str(project_id),
        roles=roles,
        request_id=str(uuid4()),
        idempotency_key=idempotency_key,
        method=method,
        path=path,
        is_admin=is_admin,
    )
    headers["X-Internal-API-Key"] = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
    return headers


def _base_url() -> str:
    return os.environ.get("COGNITIVE_RT_URL", "http://localhost:8002")


async def _proxy_error(resp: httpx.Response) -> HTTPException:
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        body = {"error": {"code": "DOWNSTREAM_ERROR", "message": resp.text}}
    if isinstance(body, dict) and "detail" in body:
        body = body["detail"]
    return HTTPException(status_code=resp.status_code, detail=body)


async def _call(
    method: str,
    path: str,
    *,
    user: dict[str, Any],
    project_id: str,
    internal_path: str,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> tuple[int, dict[str, Any]]:
    headers = _headers(user, project_id, method=method, path=internal_path, idempotency_key=idempotency_key)
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.request(
            method,
            f"{_base_url()}{internal_path}",
            json=json_body,
            params=params,
            headers=headers,
        )
    if resp.status_code >= 400:
        raise await _proxy_error(resp)
    return resp.status_code, resp.json()


async def _session_project(user: dict[str, Any], session_id: str, *, write: bool = False) -> str:
    """读取 Session 所属项目并做 BFF 项目级权限校验。"""
    # 先用 admin/service 视角查询？非 admin 需要先知道项目；internal GET 依赖 principal.project_id。
    # 通过当前用户可选项目集合无法直接读未知项目，因此由内部接口按 user 查询并返回 project_id：
    # 先使用 project_scope 第一个项目尝试；无项目直接 403。
    if authz.is_admin_user(user):
        # admin 通过内部查询；使用空 project 不行，需从 DB 查；由调用方传 project_id 或 admin 路由。
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "PROJECT_ID_REQUIRED", "message": "管理员请求需显式提供 project_id"}},
        )
    roles = authz.user_project_roles(user)
    project_ids = list(roles.keys())
    if not project_ids:
        raise HTTPException(status_code=403, detail={"error": {"code": "PROJECT_FORBIDDEN", "message": "无权访问该分析会话"}})
    for pid in project_ids:
        headers = _headers(user, pid, method="GET", path=f"/internal/v2/analysis/sessions/{session_id}")
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"{_base_url()}/internal/v2/analysis/sessions/{session_id}", headers=headers
            )
        if resp.status_code == 200:
            data = resp.json()
            actual = str(data.get("project_id") or pid)
            if actual != pid:
                continue
            authz.require_project_access(user, actual, write=write, action="访问分析会话")
            return actual
        if resp.status_code not in (403, 404):
            raise await _proxy_error(resp)
    raise HTTPException(status_code=404, detail={"error": {"code": "SESSION_NOT_FOUND", "message": "Session 不存在"}})


def build_analysis_router(
    *,
    current_user_dep,
) -> APIRouter:
    router = APIRouter(tags=["analysis-v13"])
    CurrentUser = Depends(current_user_dep)

    @router.post("/api/v2/analysis/sessions", status_code=201)
    async def create_session(
        body: AnalysisSessionCreate,
        request: Request,
        user: dict = CurrentUser,
    ):
        authz.require_project_access(user, body.project_id, write=True, action="创建分析会话")
        snapshot = dict(body.input_snapshot or {})
        snapshot.setdefault("requirement_text", body.requirement_text)
        cfg = dict(body.config or {})
        for key in ("requirement_inputs", "analysis_focus", "depth", "attachments", "raw_context_ids"):
            if key in cfg and key not in snapshot:
                snapshot[key] = cfg[key]
        payload = {
            "project_id": body.project_id,
            "title": body.title,
            "input_snapshot": snapshot,
            "source_session_id": body.source_session_id,
            "source_artifact_revision_id": body.source_artifact_revision_id,
            "initial_cognition_version": body.initial_cognition_version or 0,
        }
        idem = request.headers.get("Idempotency-Key")
        path = "/internal/v2/analysis/sessions"
        headers = _headers(user, body.project_id, method="POST", path=path, idempotency_key=idem)
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(f"{_base_url()}{path}", json=payload, headers=headers)
        if resp.status_code >= 400:
            raise await _proxy_error(resp)
        return resp.json()

    @router.get("/api/v2/analysis/sessions")
    async def list_sessions(
        request: Request,
        user: dict = CurrentUser,
        project_id: str | None = Query(default=None),
        status: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ):
        if project_id:
            authz.require_project_access(user, project_id, action="查看分析列表")
        allowed = authz.allowed_project_ids(user)
        if project_id:
            project_ids = [project_id]
        elif allowed is not None:
            project_ids = sorted(allowed)
        else:
            project_ids = []
        if allowed is not None and not project_ids:
            return {"sessions": [], "items": []}
        if allowed is None and not project_id:
            # admin 未指定项目：用项目 0 不可行，返回空提示；前端应传 project_id
            return {"sessions": [], "items": [], "requires_project_id": True}
        sessions: list[dict] = []
        for pid in project_ids:
            _, data = await _call(
                "GET",
                f"/internal/v2/analysis/sessions?project_id={pid}",
                user=user,
                project_id=pid,
                internal_path="/internal/v2/analysis/sessions",
                params={"project_id": pid, "status": status, "limit": limit},
            )
            sessions.extend(data.get("sessions") or [])
        sessions.sort(key=lambda s: s.get("created_at") or "", reverse=True)
        sessions = sessions[:limit]
        return {"sessions": sessions, "items": sessions}

    @router.get("/api/v2/analysis/sessions/{session_id}")
    async def get_session(session_id: str, user: dict = CurrentUser):
        project_id = await _session_project(user, session_id, write=False)
        _, data = await _call(
            "GET",
            f"/internal/v2/analysis/sessions/{session_id}",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/sessions/{session_id}",
        )
        return data

    @router.post("/api/v2/analysis/sessions/{session_id}/cancel")
    async def cancel_session(session_id: str, user: dict = CurrentUser):
        project_id = await _session_project(user, session_id, write=True)
        _, data = await _call(
            "POST",
            f"/internal/v2/analysis/sessions/{session_id}/cancel",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/sessions/{session_id}/cancel",
        )
        return data

    @router.post("/api/v2/analysis/sessions/{session_id}/conversation/messages", status_code=201)
    async def post_message(session_id: str, request: Request, user: dict = CurrentUser):
        body = await request.json()
        project_id = await _session_project(user, session_id, write=True)
        idem = request.headers.get("Idempotency-Key")
        headers = _headers(
            user, project_id, method="POST",
            path=f"/internal/v2/analysis/sessions/{session_id}/conversation/messages",
            idempotency_key=idem,
        )
        path = f"/internal/v2/analysis/sessions/{session_id}/conversation/messages"
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(f"{_base_url()}{path}", json=body, headers=headers)
        if resp.status_code >= 400:
            raise await _proxy_error(resp)
        return resp.json()

    @router.post("/api/v2/sessions/{session_id}/conversation/messages", status_code=201)
    async def post_message_alias(session_id: str, request: Request, user: dict = CurrentUser):
        return await post_message(session_id, request, user)

    @router.get("/api/v2/analysis/sessions/{session_id}/conversation/messages")
    async def list_messages(
        session_id: str,
        user: dict = CurrentUser,
        after_sequence: int = 0,
        limit: int = Query(default=200, ge=1, le=500),
    ):
        project_id = await _session_project(user, session_id, write=False)
        _, data = await _call(
            "GET",
            f"/internal/v2/analysis/sessions/{session_id}/conversation/messages",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/sessions/{session_id}/conversation/messages",
            params={"after_sequence": after_sequence, "limit": limit},
        )
        return data

    @router.get("/api/v2/analysis/sessions/{session_id}/runs")
    async def list_runs(session_id: str, user: dict = CurrentUser):
        project_id = await _session_project(user, session_id, write=False)
        _, data = await _call(
            "GET",
            f"/internal/v2/analysis/sessions/{session_id}/runs",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/sessions/{session_id}/runs",
        )
        return data

    @router.post("/api/v2/analysis/sessions/{session_id}/runs", status_code=201)
    async def create_run(session_id: str, request: Request, user: dict = CurrentUser):
        raw_body = await request.json()
        # 用户/LLM 不得放大预算或注入服务端 profile 快照
        allowed_keys = {"run_type", "conversation_id", "triggered_by_message_id"}
        body = {k: v for k, v in (raw_body or {}).items() if k in allowed_keys}
        project_id = await _session_project(user, session_id, write=True)
        idem = request.headers.get("Idempotency-Key")
        headers = _headers(
            user, project_id, method="POST",
            path=f"/internal/v2/analysis/sessions/{session_id}/runs",
            idempotency_key=idem,
        )
        path = f"/internal/v2/analysis/sessions/{session_id}/runs"
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(f"{_base_url()}{path}", json=body, headers=headers)
        if resp.status_code >= 400:
            raise await _proxy_error(resp)
        return resp.json()

    return router
