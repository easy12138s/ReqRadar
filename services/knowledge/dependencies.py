"""FastAPI 依赖：DB session 与内部可信 Principal 校验。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.internal_auth import verify_internal_request
from reqradar.knowledge_svc.application.principal import (
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.config import Settings, get_settings
from reqradar.knowledge_svc.embedding.client import EmbeddingClient, get_embedding_client
from reqradar.knowledge_svc.knowledge.age_store import AGEGraphStore
from reqradar.knowledge_svc.search.vector import VectorSearcher


def get_app_settings() -> Settings:
    return get_settings()


def get_session_factory(request: Request) -> Any:
    return request.app.state.session_factory


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = request.app.state.session_factory
    async with factory() as session:
        yield session


def get_policy() -> AuthorizationPolicy:
    return AuthorizationPolicy()


def get_graph_store(request: Request) -> AGEGraphStore:
    settings = request.app.state.settings
    return AGEGraphStore(settings.AGE_GRAPH_NAME)


def get_embedding_client_dep() -> EmbeddingClient:
    return get_embedding_client()


def get_vector_searcher(
    embedding_client: EmbeddingClient = Depends(get_embedding_client_dep),
) -> VectorSearcher:
    return VectorSearcher(embedding_client)


async def get_principal(request: Request) -> PrincipalContext:
    """从签名头校验并构造 PrincipalContext（不信任裸 X-Principal-*）。"""
    body = await request.body()
    settings = getattr(request.app.state, "settings", None)
    return verify_internal_request(
        method=request.method,
        path=request.url.path,
        query=request.url.query or "",
        headers=dict(request.headers),
        body=body,
        settings=settings,
    )


PrincipalDep = Depends(get_principal)
SessionDep = Depends(get_session)
PolicyDep = Depends(get_policy)
