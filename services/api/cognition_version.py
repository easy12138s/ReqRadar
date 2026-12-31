"""BFF 只读代理：Project Cognition Version（ingestion 独占写入，内部接口读取）。"""

from __future__ import annotations

import os
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException

from services.api import authz


async def fetch_cognition_version(project_id: str) -> dict[str, Any]:
    base = os.environ.get("INGESTION_SERVICE_URL", "http://localhost:8007").rstrip("/")
    headers = {"X-Internal-API-Key": os.environ.get("INTERNAL_API_KEY", "dev-internal-key")}
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{base}/internal/v2/projects/{project_id}/cognition/version", headers=headers
            )
        if resp.status_code == 200:
            return resp.json()
    except Exception:  # noqa: BLE001 - 下游不可用时返回降级版本
        pass
    return {"project_id": project_id, "version_no": 0, "status": "UNAVAILABLE"}


def build_cognition_version_router(*, current_user_dep) -> APIRouter:
    router = APIRouter(tags=["cognition-version"])
    CurrentUser = Depends(current_user_dep)

    @router.get("/api/v2/projects/{project_id}/cognition/version")
    async def get_cognition_version(project_id: str, user: dict = CurrentUser):
        authz.require_project_access(user, project_id, action="查看项目认知版本")
        return await fetch_cognition_version(project_id)

    return router
