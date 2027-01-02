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


def _ws_jwt_secret() -> str:
    """与 auth-service 的 JWT 密钥解析保持一致：开发环境允许本地默认密钥，生产缺失不回退弱密钥。"""
    secret = os.environ.get("JWT_SECRET", "").strip()
    if secret:
        return secret
    env = (os.environ.get("REQRADAR_ENV") or os.environ.get("APP_ENV") or "development").strip().lower()
    if env in ("prod", "production"):
        return ""
    return "dev-secret-not-for-production"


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
        is_admin = authz.is_admin_user(user)
        actual_role = authz.project_role(user, str(project_id)) if project_id else None
        headers = sign_principal(
            user_id=str(user.get("user_id") or "anonymous"),
            project_id=str(project_id or "global"),
            roles=["admin"] if is_admin else [actual_role or "viewer"],
            request_id="bff-notifications",
            method=method,
            path=path,
            is_admin=is_admin,
        )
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
        """全局通知 WS：校验 JWT，并按接收人轮询 cognitive-rt 持久化通知推送。"""
        from reqradar.infrastructure.auth import decode_jwt_token

        expected = _ws_jwt_secret()
        token = websocket.query_params.get("token")
        if not token:
            await websocket.close(code=4401, reason="缺少认证 token")
            return
        try:
            claims = decode_jwt_token(token, expected)
        except Exception:  # noqa: BLE001
            await websocket.close(code=4401, reason="无效或过期 token")
            return
        user_id = str(claims.get("sub") or "")
        if not user_id:
            await websocket.close(code=4401, reason="token 缺少用户身份")
            return
        await websocket.accept()

        internal_path = "/internal/v2/analysis/notifications"

        async def _fetch_notifications() -> list[dict[str, Any]]:
            headers = sign_principal(
                user_id=user_id,
                project_id="global",
                roles=["viewer"],
                request_id="bff-notifications-ws",
                method="GET",
                path=internal_path,
            )
            headers["X-Internal-API-Key"] = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(f"{_base_url()}{internal_path}", params={"limit": 50}, headers=headers)
            if resp.status_code >= 400:
                return []
            return list((resp.json() or {}).get("notifications") or [])

        seen_ids: dict[str, None] = {}

        def _remember(nid: str) -> None:
            seen_ids[nid] = None
            while len(seen_ids) > 500:
                seen_ids.pop(next(iter(seen_ids)))

        async def _poll_notifications() -> None:
            initialized = False
            while True:
                try:
                    items = await _fetch_notifications()
                    if not initialized:
                        # 首次拉取只建立基线，不把历史存量通知当新事件推送
                        for item in items:
                            nid = str(item.get("notification_id") or "")
                            if nid:
                                _remember(nid)
                        initialized = True
                    else:
                        for item in reversed(items):
                            nid = str(item.get("notification_id") or "")
                            if not nid or nid in seen_ids:
                                continue
                            _remember(nid)
                            await websocket.send_text(json.dumps({"type": "notification", "notification": item}, ensure_ascii=False))
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - 轮询失败保持连接，等待下次重试
                    pass
                await asyncio.sleep(2)

        poll_task = asyncio.create_task(_poll_notifications())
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
        finally:
            poll_task.cancel()
            try:
                await poll_task
            except BaseException:  # noqa: BLE001
                pass

    return router
