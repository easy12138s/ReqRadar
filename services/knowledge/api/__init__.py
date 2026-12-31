"""knowledge-service 内部 API 路由。"""

from fastapi import APIRouter

from services.knowledge.api.analysis_router import router as analysis_router
from services.knowledge.api.router import router

# 合并 analysis 路由到主 router，保持 `prefix=/internal/v2/knowledge`
router.include_router(analysis_router)

__all__ = ["router"]
