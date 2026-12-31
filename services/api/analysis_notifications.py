"""BFF 通知读接口与全局通知 WebSocket（仅通知，不承载 Session 事件流）。"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect

from reqradar.cognitive_rt.domain.principal import sign_principal
from services.api import authz
from services.api.analysis_proxy import _proxy_error, _base_url, _headers


def build_notification_router(*, current_user_dep) -> APIRouter:
    router = APIRouter(tags=["analysis-notifications"])
    CurrentUser = Depends(current_user_dep)

    async def _internal(method: str, path: str, user: dict, *, params=None, json_body=None):
        project_id = None
        try:
            allowed = authz.allowed_project_ids(user)
            project_id = sorted(allowed)[0] if allowed else None
        except Exception:  # noqa: BLE001
            project_id = None
        headers = sign_principal(
            user_id=str(user.get("user_id") or "anonymous"),
            project_id=str(project_id or "global"),
            roles=["owner"] if authz.is_admin_user(user) else ["viewer"],
            request_id="bff-notifications",
            method=method,
            path=path,
            is_admin=authz.is_admin_user(user),
        )
        headers["X-Internal-API-Key"] = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
        if project_id:
            headers["X-Principal-Project-Id"] = str(project_id)
            headers = {**headers, **sign_principal(
                user_id=str(user.get("user_id") or "anonymous"),
                project_id=str(project_id),
                roles=["admin"] if authz.is_admin_user(user) else ["owner"],
                request_id="bff-notifications",
                method=method,
                path=path,
                is_admin=authz.is_admin_user(user),
            )}
            headers["X-Internal-API-Key"] = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.request(method, f"{_base_url()}{path}", params=params, json=json_body, headers=headers)
        if resp.status_code >= 400:
            raise await _proxy_error(resp)
        return resp.json()

    @router.get("/api/v2/analysis/notifications")
    async def list_notifications(
        user: dict = CurrentUser,
        unread_only: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=200),
    ):
        return await _internal(
            "GET",
            "/internal/v2/analysis/notifications",
            user,
            params={"unread_only": str(unread_only).lower(), "limit": limit},
        )

    @router.get("/api/v2/notifications")
    async def list_notifications_alias(
        user: dict = CurrentUser,
        unread_only: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=200),
    ):
        return await list_notifications(user, unread_only, limit)

    @router.post("/api/v2/analysis/notifications/{notification_id}/read")
    async def read_notification(notification_id: str, user: dict = CurrentUser):
        return await _internal("POST", f"/internal/v2/analysis/notifications/{notification_id}/read", user)

    @router.post("/api/v2/notifications/{notification_id}/read")
    async def read_notification_alias(notification_id: str, user: dict = CurrentUser):
        return await read_notification(notification_id, user)

    @router.websocket("/api/v2/sessions/{session_id}/ws")
    async def legacy_session_ws(websocket: WebSocket, session_id: str):
        """v1.3 下线旧会话事件 WS：仅返回明确下线语义，不再订阅 Redis/事件流。"""
        token = websocket.query_params.get("token")
        expected = os.environ.get("JWT_SECRET", "")
        if expected and not token:
            await websocket.close(code=4003, reason="缺少认证 token")
            return
        await websocket.close(
            code=4410,
            reason="会话 WS 事件流已下线，请使用 /api/v2/sessions/{id}/conversation/stream 与 /api/v2/ws/notifications",
        )

    @router.websocket("/api/v2/ws/notifications")
    async def notifications_ws(websocket: WebSocket):
        """全局通知 WS：客户端可发送 ping/订阅；服务端推送后端通知快照。"""
        expected = os.environ.get("JWT_SECRET", "")
        token = websocket.query_params.get("token")
        if expected and not token:
            await websocket.close(code=4401)
            return
        await websocket.accept()
        try:
            while True:
                try:
                    msg = await asyncio.wait_for(websocket.receive_text(), timeout=30)
                    if msg == "ping":
                        await websocket.send_text(json.dumps({"type": "pong"}))
                except TimeoutError:
                    await websocket.send_text(json.dumps({"type": "heartbeat"}))
        except WebSocketDisconnect:
            return

    return router
