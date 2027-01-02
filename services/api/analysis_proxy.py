"""BFF 分析 v1.3 薄代理路由：鉴权 → 签名 principal → 转发 cognitive-rt。"""

from __future__ import annotations

import asyncio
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


def _service_headers() -> dict[str, str]:
    return {"X-Internal-API-Key": os.environ.get("INTERNAL_API_KEY", "dev-internal-key")}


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
    timeout: float = 30.0,
) -> tuple[int, dict[str, Any]]:
    headers = _headers(user, project_id, method=method, path=internal_path, idempotency_key=idempotency_key)
    async with httpx.AsyncClient(timeout=timeout) as client:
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


async def _lookup(kind: str, resource_id: str) -> dict[str, Any]:
    """调用 cognitive-rt 内部只读 lookup 解析资源归属项目（供 BFF 做项目级权限校验）。"""
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            f"{_base_url()}/internal/v2/analysis/lookup/{kind}/{resource_id}",
            headers=_service_headers(),
        )
    if resp.status_code >= 400:
        raise await _proxy_error(resp)
    return resp.json()


async def _session_project(user: dict[str, Any], session_id: str, *, write: bool = False) -> str:
    data = await _lookup("sessions", session_id)
    project_id = str(data.get("project_id") or "")
    if not project_id:
        raise HTTPException(status_code=404, detail={"error": {"code": "SESSION_NOT_FOUND", "message": "Session 不存在"}})
    authz.require_project_access(user, project_id, write=write, action="访问分析会话")
    return project_id


async def _resource_project(
    user: dict[str, Any], kind: str, resource_id: str, *, write: bool = False, action: str = "访问分析产物"
) -> str:
    data = await _lookup(kind, resource_id)
    project_id = str(data.get("project_id") or "")
    if not project_id:
        raise HTTPException(status_code=404, detail={"error": {"code": "RESOURCE_NOT_FOUND", "message": "资源不存在"}})
    authz.require_project_access(user, project_id, write=write, action=action)
    return project_id


async def list_project_nominations(
    project_id: str,
    user: dict[str, Any],
    status: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    authz.require_project_access(user, project_id, action="查看知识提名")
    from services.api import knowledge_proxy

    principal = knowledge_proxy.user_principal(user, project_id=project_id)
    return await knowledge_proxy.knowledge_client.list_nominations(
        principal, project_id, status=status, limit=limit
    )


async def create_project_nomination(
    project_id: str,
    user: dict[str, Any],
    body: dict[str, Any],
) -> dict[str, Any]:
    authz.require_project_access(user, project_id, write=True, action="创建知识提名")
    title = str(body.get("title") or "").strip()
    content = str(body.get("content") or "").strip()
    if not title or not content:
        raise HTTPException(status_code=422, detail={"error": {"code": "VALIDATION_ERROR", "message": "提名标题与内容不能为空"}})
    from services.api import knowledge_proxy

    principal = knowledge_proxy.user_principal(user, project_id=project_id)
    created = await knowledge_proxy.knowledge_client.create_nomination(
        principal,
        project_id=project_id,
        title=title,
        content=content,
        knowledge_type=str(body.get("knowledge_type") or "constraint"),
        source_type="USER",
        session_id=str(body["session_id"]) if body.get("session_id") else None,
        run_id=str(body["run_id"]) if body.get("run_id") else None,
        actor=str(user.get("user_id") or "user"),
    )
    if body.get("submit", True) and created.get("id"):
        try:
            created = await knowledge_proxy.knowledge_client.submit_nomination(
                principal, str(created["id"]), actor=str(user.get("user_id") or "user")
            )
        except Exception:  # noqa: BLE001 - 草稿已创建时保留草稿返回，不因自动送审失败丢提名
            pass
    return created


async def submit_project_nomination(
    project_id: str,
    nomination_id: str,
    user: dict[str, Any],
) -> dict[str, Any]:
    authz.require_project_access(user, project_id, write=True, action="提交知识提名")
    from services.api import knowledge_proxy

    principal = knowledge_proxy.user_principal(user, project_id=project_id)
    return await knowledge_proxy.knowledge_client.submit_nomination(
        principal, nomination_id, actor=str(user.get("user_id") or "user")
    )


def build_analysis_router(
    *,
    current_user_dep,
    db_session_dep,
) -> APIRouter:
    router = APIRouter(tags=["analysis-v13"])
    CurrentUser = Depends(current_user_dep)

    @router.post("/api/v2/analysis/sessions", status_code=201)
    @router.post("/api/v2/sessions", status_code=201)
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
    @router.get("/api/v2/sessions")
    async def list_sessions(
        request: Request,
        user: dict = CurrentUser,
        project_id: str | None = Query(default=None),
        status: str | None = Query(default=None),
        q: str | None = Query(default=None),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        session=Depends(db_session_dep),
    ):
        if project_id:
            authz.require_project_access(user, project_id, action="查看分析列表")
            project_ids = [project_id]
        else:
            allowed = authz.allowed_project_ids(user)
            if allowed is not None:
                project_ids = sorted(allowed)
            else:
                from sqlalchemy import select

                from reqradar.kernel.models import Project

                rows = (
                    await session.execute(select(Project.id).where(Project.is_active.is_(True)))
                ).scalars().all()
                project_ids = sorted(str(r) for r in rows)
        project_ids = project_ids[:100]
        if not project_ids:
            return {"sessions": [], "items": [], "total": 0, "limit": limit, "offset": offset}
        # 多项目并行拉取（每项目取 offset+limit 头部候选），合并排序后切片，避免前端 N 次串行请求与假分页
        fetch_limit = min(200, int(offset) + int(limit))

        async def _fetch(pid: str) -> dict[str, Any]:
            _, data = await _call(
                "GET",
                "/internal/v2/analysis/sessions",
                user=user,
                project_id=pid,
                internal_path="/internal/v2/analysis/sessions",
                params={k: v for k, v in {"project_id": pid, "status": status, "q": q, "limit": fetch_limit, "offset": offset if int(offset) > 0 and len(project_ids) == 1 else None}.items() if v is not None},
            )
            return data

        results = await asyncio.gather(*[_fetch(pid) for pid in project_ids])
        merged: list[dict[str, Any]] = []
        total = 0
        for data in results:
            batch = data.get("sessions") or data.get("items") or []
            merged.extend(batch)
            total += int(data.get("total") if data.get("total") is not None else len(batch))
        merged.sort(key=lambda s: s.get("updated_at") or s.get("created_at") or "", reverse=True)
        page = merged[int(offset): int(offset) + int(limit)]
        return {"sessions": page, "items": page, "total": total, "limit": limit, "offset": offset}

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

    @router.get("/api/v2/sessions/{session_id}")
    async def get_session_alias(session_id: str, user: dict = CurrentUser):
        return await get_session(session_id, user)

    @router.post("/api/v2/analysis/sessions/{session_id}/cancel")
    @router.post("/api/v2/sessions/{session_id}/cancel")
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

    @router.post("/api/v2/analysis/sessions/{session_id}/finalize")
    @router.post("/api/v2/sessions/{session_id}/finalize")
    async def finalize_session(session_id: str, request: Request, user: dict = CurrentUser):
        raw = await request.body()
        body = {}
        if raw:
            try:
                body = await request.json()
            except Exception:  # noqa: BLE001
                body = {}
        project_id = await _session_project(user, session_id, write=True)
        idem = request.headers.get("Idempotency-Key")
        _, data = await _call(
            "POST",
            f"/internal/v2/analysis/sessions/{session_id}/finalize",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/sessions/{session_id}/finalize",
            json_body=body,
            idempotency_key=idem,
        )
        return data

    @router.get("/api/v2/analysis/sessions/{session_id}/finalization")
    @router.get("/api/v2/sessions/{session_id}/finalization")
    async def get_finalization(session_id: str, user: dict = CurrentUser):
        project_id = await _session_project(user, session_id, write=False)
        _, data = await _call(
            "GET",
            f"/internal/v2/analysis/sessions/{session_id}/finalization",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/sessions/{session_id}/finalization",
        )
        return data

    @router.post("/api/v2/analysis/sessions/{session_id}/conversation/messages", status_code=201)
    @router.post("/api/v2/sessions/{session_id}/conversation/messages", status_code=201)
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

    @router.get("/api/v2/analysis/sessions/{session_id}/conversation/messages")
    @router.get("/api/v2/sessions/{session_id}/conversation/messages")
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

    @router.get("/api/v2/sessions/{session_id}/runs")
    async def get_session_execution_runs(
        session_id: str,
        user: dict = CurrentUser,
        session=Depends(db_session_dep),
    ):
        """执行记录/LLM 调用追踪（项目权限可见；不返回密钥/正文）。"""
        await _session_project(user, session_id, write=False)
        from services.api import llm_admin

        return await llm_admin.session_execution_trace(session, session_id)

    @router.post("/api/v2/analysis/sessions/{session_id}/runs", status_code=201)
    @router.post("/api/v2/sessions/{session_id}/runs", status_code=201)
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
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(f"{_base_url()}{path}", json=body, headers=headers)
        if resp.status_code >= 400:
            raise await _proxy_error(resp)
        return resp.json()

    @router.get("/api/v2/analysis/sessions/{session_id}/artifacts")
    @router.get("/api/v2/sessions/{session_id}/artifacts")
    async def list_artifacts(session_id: str, user: dict = CurrentUser):
        project_id = await _session_project(user, session_id, write=False)
        _, data = await _call(
            "GET",
            f"/internal/v2/analysis/sessions/{session_id}/artifacts",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/sessions/{session_id}/artifacts",
        )
        return data

    @router.get("/api/v2/artifacts/{artifact_id}/revisions")
    async def list_revisions(artifact_id: str, user: dict = CurrentUser):
        project_id = await _resource_project(user, "artifacts", artifact_id, write=False)
        _, data = await _call(
            "GET",
            f"/internal/v2/analysis/artifacts/{artifact_id}/revisions",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/artifacts/{artifact_id}/revisions",
        )
        return data

    @router.post("/api/v2/artifacts/{artifact_id}/revisions", status_code=201)
    async def create_revision(artifact_id: str, request: Request, user: dict = CurrentUser):
        body = await request.json()
        project_id = await _resource_project(user, "artifacts", artifact_id, write=True, action="创建产物修订")
        idem = request.headers.get("Idempotency-Key")
        _, data = await _call(
            "POST",
            f"/internal/v2/analysis/artifacts/{artifact_id}/revisions",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/artifacts/{artifact_id}/revisions",
            json_body=body,
            idempotency_key=idem,
            timeout=180.0,
        )
        return data

    @router.get("/api/v2/revisions/{revision_id}/quality")
    async def get_revision_quality(revision_id: str, user: dict = CurrentUser):
        project_id = await _resource_project(user, "revisions", revision_id, write=False)
        _, data = await _call(
            "GET",
            f"/internal/v2/analysis/revisions/{revision_id}/quality",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/revisions/{revision_id}/quality",
        )
        return data

    @router.post("/api/v2/revisions/{revision_id}/quality/override")
    async def override_quality(revision_id: str, request: Request, user: dict = CurrentUser):
        body = await request.json()
        project_id = await _resource_project(user, "revisions", revision_id, write=True, action="覆盖质量警告")
        idem = request.headers.get("Idempotency-Key")
        _, data = await _call(
            "POST",
            f"/internal/v2/analysis/revisions/{revision_id}/quality/override",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/revisions/{revision_id}/quality/override",
            json_body=body,
            idempotency_key=idem,
        )
        return data

    @router.get("/api/v2/sessions/{session_id}/evidence")
    @router.get("/api/v2/analysis/sessions/{session_id}/evidence")
    async def list_evidence(
        session_id: str,
        user: dict = CurrentUser,
        type: str | None = Query(default=None),
        status: str | None = Query(default=None),
        min_confidence: float | None = Query(default=None),
        context_kind: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ):
        project_id = await _session_project(user, session_id, write=False)
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if type is not None:
            params["type"] = type
        if status is not None:
            params["status"] = status
        if min_confidence is not None:
            params["min_confidence"] = min_confidence
        if context_kind is not None:
            params["context_kind"] = context_kind
        _, data = await _call(
            "GET",
            f"/internal/v2/analysis/sessions/{session_id}/evidence",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/sessions/{session_id}/evidence",
            params=params,
        )
        return data

    @router.get("/api/v2/projects/{project_id}/knowledge/nominations")
    async def list_nominations(
        project_id: str,
        user: dict = CurrentUser,
        status: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ):
        return await list_project_nominations(project_id, user, status=status, limit=limit)

    @router.post("/api/v2/projects/{project_id}/knowledge/nominations", status_code=201)
    async def create_nomination(
        project_id: str,
        body: dict[str, Any],
        user: dict = CurrentUser,
    ):
        return await create_project_nomination(project_id, user, body)

    @router.post("/api/v2/projects/{project_id}/knowledge/nominations/{nomination_id}/submit")
    async def submit_nomination(
        project_id: str,
        nomination_id: str,
        user: dict = CurrentUser,
    ):
        return await submit_project_nomination(project_id, nomination_id, user)

    @router.get("/api/v2/analysis/sessions/{session_id}/execution-summary")
    async def execution_summary(session_id: str, user: dict = CurrentUser):
        project_id = await _session_project(user, session_id, write=False)
        _, data = await _call(
            "GET",
            f"/internal/v2/analysis/sessions/{session_id}/execution-summary",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/sessions/{session_id}/execution-summary",
        )
        return data

    @router.post("/api/v2/analysis/sessions/{session_id}/runs/{run_id}/cancel")
    async def cancel_session_run(session_id: str, run_id: str, user: dict = CurrentUser):
        project_id = await _session_project(user, session_id, write=True)
        _, data = await _call(
            "POST",
            f"/internal/v2/analysis/runs/{run_id}/cancel",
            user=user,
            project_id=project_id,
            internal_path=f"/internal/v2/analysis/runs/{run_id}/cancel",
        )
        return data

    return router
