"""`/internal/v2/knowledge/*` 内部 API 路由（全部强制可信 Principal 鉴权）。"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application import audit as audit_app
from reqradar.knowledge_svc.application import governance as governance_app
from reqradar.knowledge_svc.application import graph as graph_app
from reqradar.knowledge_svc.application import nodes as nodes_app
from reqradar.knowledge_svc.application import profile as profile_app
from reqradar.knowledge_svc.application import reindex as reindex_app
from reqradar.knowledge_svc.application import requirements as requirements_app
from reqradar.knowledge_svc.application import revisions as revisions_app
from reqradar.knowledge_svc.application import search as search_app
from reqradar.knowledge_svc.application import stats as stats_app
from reqradar.knowledge_svc.application import submit as submit_app
from reqradar.knowledge_svc.application import watermarks as watermarks_app
from reqradar.knowledge_svc.application.principal import (
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.embedding.client import EmbeddingClient
from reqradar.knowledge_svc.knowledge.age_store import AGEGraphStore
from reqradar.knowledge_svc.search.vector import VectorSearcher
from services.knowledge.dependencies import (
    get_embedding_client_dep,
    get_graph_store,
    get_policy,
    get_principal,
    get_session,
    get_vector_searcher,
)
from services.knowledge.schemas import (
    ApproveRequest,
    FreshnessReconcileRequest,
    GovernanceRecomputeRequest,
    GraphTraverseRequest,
    ProfilePutRequest,
    ProfilesBatchRequest,
    ReindexRequest,
    RejectRequest,
    RequirementSyncRequest,
    RestoreRequest,
    SearchRequest,
    StatsBatchRequest,
    SubmissionProcessRequest,
    SubmitRequest,
    VerifyRequest,
    WatermarkCreateRequest,
)

router = APIRouter()

# 总览页 embedding 健康探测短缓存：避免每次打开总览都等待不可达的 embedding（同时限制单次等待上限）
_EMBED_HEALTH_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_EMBED_HEALTH_TTL_SECONDS = 15.0
_EMBED_HEALTH_TIMEOUT_SECONDS = 1.5


async def _embedding_health(settings: Any) -> dict[str, Any]:
    from reqradar.knowledge_svc.health import check_embedding

    key = f"{settings.EMBEDDING_HOST}:{settings.EMBEDDING_PORT}:{settings.EMBEDDING_PROFILE}"
    cached = _EMBED_HEALTH_CACHE.get(key)
    if cached is not None and time.monotonic() - cached[0] < _EMBED_HEALTH_TTL_SECONDS:
        return cached[1]
    try:
        check = await asyncio.wait_for(
            check_embedding(settings), timeout=_EMBED_HEALTH_TIMEOUT_SECONDS
        )
    except Exception as exc:  # noqa: BLE001 - 健康探测失败降级为不可达
        check = {"ok": False, "error": type(exc).__name__}
    result = {
        "ok": bool(check.get("ok")),
        "model": check.get("model"),
        "dimension": check.get("dimension"),
        "has_rerank": check.get("has_rerank"),
        "profile": check.get("profile"),
        "error": check.get("error"),
    }
    _EMBED_HEALTH_CACHE[key] = (time.monotonic(), result)
    return result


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


@router.post("/search")
async def search(
    body: SearchRequest,
    request: Request,
    principal: PrincipalContext = Depends(get_principal),
    embedding_client: EmbeddingClient = Depends(get_embedding_client_dep),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await search_app.search_knowledge(
        session_factory=request.app.state.session_factory,
        embedding_client=embedding_client,
        graph_store=graph_store,
        principal=principal,
        project_id=body.project_id,
        query=body.query,
        node_types=tuple(body.node_types) if body.node_types else None,
        tags=tuple(body.tags) if body.tags else None,
        tags_op=body.tags_op,
        freshness=body.freshness,
        confidence_min=body.confidence_min,
        status=body.status,
        top_k=body.top_k,
        min_score=body.min_score,
        match_mode=body.match_mode,
        fields=tuple(body.fields) if body.fields is not None else None,
        include_full_content=body.include_full_content,
        skip_rerank=body.skip_rerank,
        semantic_tags=body.semantic_tags,
        graph_node_id=body.graph_node_id,
        graph_depth=body.graph_depth,
        policy=policy,
    )


@router.get("/nodes/{node_id}")
async def get_node(
    node_id: uuid.UUID,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await nodes_app.get_node_detail(session, principal, node_id, policy=policy)


@router.get("/nodes")
async def list_nodes(
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
    project_id: uuid.UUID | None = None,
    node_type: str | None = None,
    node_types: list[str] | None = Query(default=None),
    title: str | None = None,
    external_id: str | None = None,
    requirement_key: str | None = None,
    module_name: str | None = None,
    module_kind: str | None = None,
    tags: list[str] | None = Query(default=None),
    tags_op: str = "all",
    status: str = "approved",
    freshness: str | None = None,
    confidence_min: float | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    order_by: str = "created_at",
    order: str = "desc",
) -> dict[str, Any]:
    return await nodes_app.list_nodes(
        session,
        principal,
        project_id=project_id,
        node_type=node_type,
        node_types=tuple(node_types) if node_types else None,
        title=title,
        external_id=external_id,
        requirement_key=requirement_key,
        module_name=module_name,
        module_kind=module_kind,
        tags=tuple(tags) if tags else None,
        tags_op=tags_op,
        status=status,
        freshness=freshness,
        confidence_min=confidence_min,
        created_after=created_after,
        created_before=created_before,
        limit=limit,
        offset=offset,
        order_by=order_by,
        order=order,
        policy=policy,
    )


@router.get("/wiki-references")
async def wiki_references(
    project_id: uuid.UUID,
    session_id: str,
    wiki_revision: int,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await nodes_app.find_wiki_references(
        session,
        principal,
        project_id=project_id,
        session_id=session_id,
        wiki_revision=wiki_revision,
        policy=policy,
    )


@router.post("/nodes/{node_id}/verify")
async def verify_node(
    node_id: uuid.UUID,
    body: VerifyRequest,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await governance_app.verify_node(
        session, principal, node_id, note=body.note, policy=policy
    )


@router.post("/governance/mark-stale")
async def mark_stale_nodes(
    project_id: uuid.UUID | None = None,
    stale_after_days: int | None = None,
    limit: int = Query(default=500, ge=1, le=2000),
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    from reqradar.knowledge_svc.errors import ForbiddenError

    if principal.role not in {"admin", "service"}:
        raise ForbiddenError(
            "仅管理员/服务主体可执行 freshness 标记任务", code="GOVERNANCE_FORBIDDEN"
        )
    if principal.effective_read_only:
        raise ForbiddenError(
            "当前主体为只读，禁止执行 freshness 标记任务", code="READ_ONLY_FORBIDDEN"
        )
    scoped_project_ids: set[uuid.UUID] | None = None
    if project_id is not None:
        policy.require_write(principal, project_id)
    elif not (principal.role == "admin" and principal.project_scope is None):
        policy.require_any_project(principal)
        scoped_project_ids = set(principal.project_scope or ())
    result = await governance_app.mark_stale_nodes(
        session,
        stale_after_days=stale_after_days,
        project_id=project_id,
        project_ids=scoped_project_ids,
        limit=limit,
    )
    await session.commit()
    return result


@router.post("/projects/{project_id}/governance/recompute")
async def recompute_governance(
    project_id: uuid.UUID,
    body: GovernanceRecomputeRequest,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    if principal.role == "service":
        policy.require_write(principal, project_id)
    else:
        policy.require_manage(principal, project_id)
    result = await governance_app.recompute_governance(
        session,
        project_id=project_id,
        dry_run=body.dry_run,
        limit=body.limit,
        actor=principal.actor_id,
    )
    if not body.dry_run:
        await session.commit()
    return result


@router.post("/projects/{project_id}/watermarks")
async def create_watermark(
    project_id: uuid.UUID,
    body: WatermarkCreateRequest,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    result = await watermarks_app.create_watermark(
        session,
        principal,
        project_id,
        body.label,
        body.source_revisions,
        indexed_revision=body.indexed_revision,
        policy=policy,
    )
    await session.commit()
    return result


@router.get("/projects/{project_id}/watermarks")
async def list_watermarks(
    project_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await watermarks_app.list_watermarks(
        session, principal, project_id, limit=limit, offset=offset, policy=policy
    )


@router.get("/projects/{project_id}/watermarks/{watermark_id}")
async def get_watermark(
    project_id: uuid.UUID,
    watermark_id: uuid.UUID,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await watermarks_app.get_watermark(
        session, principal, project_id, watermark_id, policy=policy
    )


@router.get("/projects/{project_id}/changes")
async def diff_watermarks(
    project_id: uuid.UUID,
    from_id: uuid.UUID = Query(alias="from"),
    to_id: str | None = Query(default="latest", alias="to"),
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await watermarks_app.diff_watermarks(
        session, principal, project_id, from_id, to_id, policy=policy
    )


@router.post("/projects/{project_id}/freshness/reconcile")
async def reconcile_source_freshness(
    project_id: uuid.UUID,
    body: FreshnessReconcileRequest,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    policy.require_write(principal, project_id)
    result = await governance_app.reconcile_source_freshness(
        session,
        project_id=project_id,
        source_revisions=body.source_revisions,
        dry_run=body.dry_run,
        limit=body.limit,
        actor=principal.actor_id,
    )
    if not body.dry_run:
        await session.commit()
    return result


@router.post("/projects/{project_id}/archive")
async def archive_project(
    project_id: uuid.UUID,
    reason: str = "project_deleted",
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await nodes_app.archive_project_nodes(
        session, principal, project_id, reason=reason, policy=policy
    )


@router.post("/nodes/{node_id}/archive")
async def archive_node(
    node_id: uuid.UUID,
    reason: str | None = None,
    freshness: str | None = None,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await nodes_app.archive_node(
        session,
        principal,
        node_id,
        reason=reason,
        freshness=freshness,
        policy=policy,
    )


@router.get("/nodes/{node_id}/revisions")
async def list_node_revisions(
    node_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await revisions_app.list_node_revisions(
        session, principal, node_id, limit=limit, offset=offset, policy=policy
    )


@router.get("/nodes/{node_id}/revisions/{version}")
async def get_node_revision(
    node_id: uuid.UUID,
    version: int,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await revisions_app.get_node_revision(
        session, principal, node_id, version, policy=policy
    )


@router.post("/nodes/{node_id}/restore")
async def restore_node_revision(
    node_id: uuid.UUID,
    body: RestoreRequest,
    request: Request,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    embedding_client: EmbeddingClient = Depends(get_embedding_client_dep),
    vector_searcher: VectorSearcher = Depends(get_vector_searcher),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await revisions_app.restore_node_revision(
        session,
        principal,
        node_id,
        body.version,
        body.operation_id,
        graph_store,
        embedding_client,
        vector_searcher,
        policy,
        request.app.state.session_factory,
    )


@router.post("/submit")
async def submit(
    body: SubmitRequest,
    request: Request,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    embedding_client: EmbeddingClient = Depends(get_embedding_client_dep),
    vector_searcher: VectorSearcher = Depends(get_vector_searcher),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await submit_app.submit_knowledge(
        session,
        principal=principal,
        project_id=body.project_id,
        items=body.items,
        operation_id=body.operation_id,
        batch_type=body.batch_type,
        submission_id=body.submission_id,
        graph_store=graph_store,
        embedding_client=embedding_client,
        vector_searcher=vector_searcher,
        policy=policy,
        session_factory=request.app.state.session_factory,
    )


@router.get("/batches/{batch_id}")
async def get_batch(
    batch_id: uuid.UUID,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await submit_app.get_batch(session, principal, batch_id, policy=policy)


@router.get("/batches/by-operation/{operation_id}")
async def get_batch_by_operation(
    operation_id: str,
    project_id: uuid.UUID,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await submit_app.get_batch_by_operation(
        session, principal, project_id, operation_id, policy=policy
    )


@router.get("/submissions/{submission_id}/batches")
async def list_submission_batches(
    submission_id: uuid.UUID,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await submit_app.list_submission_batches(
        session, principal, submission_id, policy=policy
    )


@router.get("/pending")
async def list_pending(
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
    project_id: uuid.UUID | None = None,
    submission_id: uuid.UUID | None = None,
    batch_type: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await submit_app.list_pending(
        session,
        principal,
        project_id=project_id,
        submission_id=submission_id,
        batch_type=batch_type,
        limit=limit,
        offset=offset,
        policy=policy,
    )


@router.post("/batches/{batch_id}/approve")
async def approve_batch(
    batch_id: uuid.UUID,
    body: ApproveRequest,
    request: Request,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    embedding_client: EmbeddingClient = Depends(get_embedding_client_dep),
    vector_searcher: VectorSearcher = Depends(get_vector_searcher),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await submit_app.approve_batch(
        session,
        principal=principal,
        batch_id=batch_id,
        graph_store=graph_store,
        embedding_client=embedding_client,
        vector_searcher=vector_searcher,
        review_comment=body.review_comment,
        policy=policy,
        session_factory=request.app.state.session_factory,
    )


@router.post("/batches/{batch_id}/reject")
async def reject_batch(
    batch_id: uuid.UUID,
    body: RejectRequest,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await submit_app.reject_batch(
        session,
        principal=principal,
        batch_id=batch_id,
        review_comment=body.review_comment,
        policy=policy,
    )


@router.post("/batches/{batch_id}/auto-process")
async def auto_process_batch(
    batch_id: uuid.UUID,
    request: Request,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    embedding_client: EmbeddingClient = Depends(get_embedding_client_dep),
    vector_searcher: VectorSearcher = Depends(get_vector_searcher),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await submit_app.auto_process_batch_service(
        session,
        principal=principal,
        batch_id=batch_id,
        graph_store=graph_store,
        embedding_client=embedding_client,
        vector_searcher=vector_searcher,
        policy=policy,
        session_factory=request.app.state.session_factory,
    )


@router.post("/batches/submission/{submission_id}/process")
async def process_submission(
    submission_id: uuid.UUID,
    body: SubmissionProcessRequest,
    request: Request,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    embedding_client: EmbeddingClient = Depends(get_embedding_client_dep),
    vector_searcher: VectorSearcher = Depends(get_vector_searcher),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await submit_app.review_submission(
        session,
        principal=principal,
        submission_id=submission_id,
        action=body.action,
        review_comment=body.review_comment,
        batch_ids=body.batch_ids,
        limit=body.limit,
        graph_store=graph_store,
        embedding_client=embedding_client,
        vector_searcher=vector_searcher,
        policy=policy,
        session_factory=request.app.state.session_factory,
    )


@router.post("/batches/process")
async def process_batches(
    body: SubmissionProcessRequest,
    request: Request,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    embedding_client: EmbeddingClient = Depends(get_embedding_client_dep),
    vector_searcher: VectorSearcher = Depends(get_vector_searcher),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await submit_app.review_submission(
        session,
        principal=principal,
        submission_id=None,
        action=body.action,
        review_comment=body.review_comment,
        batch_ids=body.batch_ids,
        limit=body.limit,
        graph_store=graph_store,
        embedding_client=embedding_client,
        vector_searcher=vector_searcher,
        policy=policy,
        session_factory=request.app.state.session_factory,
    )


@router.get("/overview")
async def get_overview(
    request: Request,
    project_id: uuid.UUID,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    """项目知识可视化总览（节点/边分布、向量就绪、质量报告、待审与最近变更）。"""
    settings = request.app.state.settings
    embedding_health = await _embedding_health(settings)
    return await stats_app.get_project_overview(
        session,
        principal,
        project_id,
        graph_store=graph_store,
        embedding_health=embedding_health,
        policy=policy,
    )


@router.get("/graph")
async def graph_overview(
    project_id: uuid.UUID,
    node_types: list[str] | None = Query(default=None),
    status: str = Query(default="approved"),
    freshness: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=300, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await graph_app.graph_overview(
        session,
        graph_store,
        principal=principal,
        project_id=project_id,
        node_types=tuple(node_types) if node_types else None,
        status=status,
        freshness=freshness,
        q=q,
        limit=limit,
        offset=offset,
        policy=policy,
    )


@router.get("/graph/explorer")
async def graph_explorer(
    project_id: uuid.UUID,
    status: str = Query(default="all"),
    limit: int = Query(default=5000, ge=1, le=5000),
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await graph_app.graph_explorer(
        session,
        graph_store,
        principal=principal,
        project_id=project_id,
        status=status,
        limit=limit,
        policy=policy,
    )


@router.get("/graph/tree")
async def graph_tree(
    project_id: uuid.UUID,
    status: str = Query(default="approved"),
    q: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await graph_app.graph_tree(
        session,
        graph_store,
        principal=principal,
        project_id=project_id,
        status=status,
        q=q,
        limit=limit,
        offset=offset,
        policy=policy,
    )


@router.get("/graph/neighbors")
async def graph_neighbors(
    project_id: uuid.UUID,
    node_id: uuid.UUID,
    edge_type: str | None = None,
    depth: int = Query(default=1, ge=1, le=5),
    limit: int = Query(default=100, ge=1, le=500),
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await graph_app.graph_neighbors(
        session,
        graph_store,
        principal=principal,
        project_id=project_id,
        node_id=node_id,
        edge_type=edge_type,
        depth=depth,
        limit=limit,
        policy=policy,
    )


@router.get("/graph/path")
async def graph_path(
    project_id: uuid.UUID,
    from_id: uuid.UUID,
    to_id: uuid.UUID,
    max_depth: int = Query(default=5, ge=1, le=5),
    limit: int = Query(default=5, ge=1, le=20),
    edge_type: str | None = None,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await graph_app.graph_path(
        session,
        graph_store,
        principal=principal,
        project_id=project_id,
        from_id=from_id,
        to_id=to_id,
        max_depth=max_depth,
        limit=limit,
        edge_type=edge_type,
        policy=policy,
    )


@router.get("/graph/subgraph")
async def graph_subgraph(
    project_id: uuid.UUID,
    node_id: uuid.UUID,
    depth: int = Query(default=2, ge=1, le=5),
    max_nodes: int = Query(default=200, ge=1, le=1000),
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await graph_app.graph_subgraph(
        session,
        graph_store,
        principal=principal,
        project_id=project_id,
        node_id=node_id,
        depth=depth,
        max_nodes=max_nodes,
        policy=policy,
    )


@router.post("/graph/traverse")
async def graph_traverse(
    body: GraphTraverseRequest,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await graph_app.graph_traverse(
        session,
        graph_store,
        principal=principal,
        project_id=body.project_id,
        node_id=body.node_id,
        edge_types=tuple(body.edge_types) if body.edge_types else None,
        node_types=tuple(body.node_types) if body.node_types else None,
        depth=body.depth,
        limit=body.limit,
        barrier_node_types=(tuple(body.barrier_node_types) if body.barrier_node_types else None),
        policy=policy,
    )


@router.post("/reindex")
async def create_reindex(
    body: ReindexRequest,
    request: Request,
    principal: PrincipalContext = Depends(get_principal),
    embedding_client: EmbeddingClient = Depends(get_embedding_client_dep),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await reindex_app.create_reindex_task(
        principal=principal,
        project_id=body.project_id,
        node_ids=body.node_ids,
        batch_size=body.batch_size,
        session_factory=request.app.state.session_factory,
        embedding_client=embedding_client,
        policy=policy,
    )


@router.get("/reindex/{task_id}")
async def get_reindex(
    task_id: uuid.UUID,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await reindex_app.get_reindex_task(session, principal, task_id, policy=policy)


@router.get("/reindex")
async def list_reindex(
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
    project_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await reindex_app.list_reindex_tasks(
        session,
        principal,
        project_id=project_id,
        limit=limit,
        offset=offset,
        policy=policy,
    )


@router.get("/audit")
async def audit_query(
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
    project_id: uuid.UUID | None = None,
    actor: str | None = None,
    action: str | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
    node_type: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await audit_app.query_audit(
        session,
        principal,
        project_id=project_id,
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        node_type=node_type,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
        offset=offset,
        policy=policy,
    )


@router.get("/profile")
async def get_profile(
    project_id: uuid.UUID,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await profile_app.get_profile(session, principal, project_id, policy=policy)


@router.put("/profile")
async def put_profile(
    body: ProfilePutRequest,
    request: Request,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    embedding_client: EmbeddingClient = Depends(get_embedding_client_dep),
    vector_searcher: VectorSearcher = Depends(get_vector_searcher),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    payload = body.model_dump(exclude={"project_id", "operation_id"}, exclude_none=True)
    return await profile_app.put_profile(
        session,
        principal=principal,
        project_id=body.project_id,
        payload=payload,
        operation_id=body.operation_id,
        graph_store=graph_store,
        embedding_client=embedding_client,
        vector_searcher=vector_searcher,
        policy=policy,
        session_factory=request.app.state.session_factory,
    )


@router.post("/profiles/batch")
async def get_profiles_batch(
    body: ProfilesBatchRequest,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await profile_app.get_profiles_batch(
        session, principal, body.project_ids, policy=policy
    )


@router.get("/stats")
async def get_stats(
    project_id: uuid.UUID,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await stats_app.get_project_stats(session, principal, project_id, policy=policy)


@router.post("/stats/batch")
async def get_stats_batch(
    body: StatsBatchRequest,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await stats_app.get_projects_stats(session, principal, body.project_ids, policy=policy)


@router.get("/stats/topics")
async def get_stats_topics(
    project_ids: list[uuid.UUID] | None = Query(default=None),
    limit: int = Query(default=10, ge=1, le=50),
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    return await stats_app.get_knowledge_topics(
        session,
        principal,
        project_ids,
        limit=limit,
        policy=policy,
    )


@router.post("/requirements/sync")
async def sync_requirement(
    body: RequirementSyncRequest,
    request: Request,
    principal: PrincipalContext = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    graph_store: AGEGraphStore = Depends(get_graph_store),
    embedding_client: EmbeddingClient = Depends(get_embedding_client_dep),
    vector_searcher: VectorSearcher = Depends(get_vector_searcher),
    policy: AuthorizationPolicy = Depends(get_policy),
) -> dict[str, Any]:
    requirement = {
        key: getattr(body, key)
        for key in (
            "title",
            "content",
            "priority",
            "module",
            "acceptance_criteria",
            "source_doc",
            "source_ref",
            "version",
            "tags",
            "release_id",
            "document_id",
            "doc_ref",
            "doc_refs",
            "evidence",
            "related_relations",
            "analysis_session_id",
            "requirement_key",
            "source_document_id",
            "supersedes_external_id",
            "version_of_external_id",
        )
        if getattr(body, key) is not None
    }
    return await requirements_app.sync_requirement(
        session,
        principal=principal,
        project_id=body.project_id,
        operation_id=body.operation_id,
        external_id=body.external_id,
        requirement=requirement,
        archived=body.archived,
        auto_approve=body.auto_approve,
        graph_store=graph_store,
        embedding_client=embedding_client,
        vector_searcher=vector_searcher,
        policy=policy,
        session_factory=request.app.state.session_factory,
    )
