"""BFF 分析 SSE 流式代理（Last-Event-ID 续读；客户端断开不影响 Run）。"""

from __future__ import annotations

import os
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from services.api import authz
from services.api.analysis_proxy import _headers, _proxy_error, _session_project, _base_url


def build_sse_router(*, current_user_dep) -> APIRouter:
    router = APIRouter(tags=["analysis-sse"])
    CurrentUser = Depends(current_user_dep)

    async def _stream(session_id: str, request: Request, user: dict, last_event_id: int | None):
        project_id = await _session_project(user, session_id, write=False)
        header_last = request.headers.get("Last-Event-ID")
        if last_event_id is None and header_last:
            try:
                last_event_id = int(header_last)
            except ValueError:
                last_event_id = None
        params: dict[str, Any] = {"follow": True}
        if last_event_id is not None:
            params["last_event_id"] = int(last_event_id)
        headers = _headers(
            user,
            project_id,
            method="GET",
            path=f"/internal/v2/analysis/sessions/{session_id}/stream",
        )
        internal_url = f"{_base_url()}/internal/v2/analysis/sessions/{session_id}/stream"

        async def event_gen():
            timeout = httpx.Timeout(connect=10.0, read=None, write=10.0, pool=10.0)
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    async with client.stream("GET", internal_url, params=params, headers=headers) as resp:
                        if resp.status_code >= 400:
                            body = await resp.aread()
                            yield f"event: error\ndata: {body.decode('utf-8', errors='replace')}\n\n"
                            return
                        async for chunk in resp.aiter_bytes():
                            if await request.is_disconnected():
                                break
                            yield chunk
            except Exception as exc:  # noqa: BLE001 - SSE 连接错误以事件返回
                yield f"event: error\ndata: {{\"code\":\"SSE_UPSTREAM_ERROR\",\"message\":\"{type(exc).__name__}\"}}\n\n"

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    @router.get("/api/v2/analysis/sessions/{session_id}/conversation/stream")
    async def stream_v13(
        session_id: str,
        request: Request,
        user: dict = CurrentUser,
        last_event_id: int | None = Query(default=None),
    ):
        return await _stream(session_id, request, user, last_event_id)

    @router.get("/api/v2/sessions/{session_id}/conversation/stream")
    async def stream_alias(
        session_id: str,
        request: Request,
        user: dict = CurrentUser,
        last_event_id: int | None = Query(default=None),
    ):
        return await _stream(session_id, request, user, last_event_id)

    return router
