"""`/internal/v2/knowledge/*` 内部 API 路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from reqradar.knowledge_svc.application.principal import PrincipalContext
from services.knowledge.dependencies import get_principal

router = APIRouter()


@router.get("/whoami")
async def whoami(principal: PrincipalContext = Depends(get_principal)) -> dict:
    """内部鉴权自检：返回经服务签名校验后的 PrincipalContext。"""
    return {
        "actor_id": principal.actor_id,
        "role": principal.role,
        "project_scope": (
            sorted(str(pid) for pid in principal.project_scope)
            if principal.project_scope is not None
            else None
        ),
        "read_only": principal.read_only,
        "lax_mode": principal.lax_mode,
        "display_name": principal.display_name,
        "caller_service": principal.caller_service,
        "key_id": principal.key_id,
        "request_id": principal.request_id,
    }
