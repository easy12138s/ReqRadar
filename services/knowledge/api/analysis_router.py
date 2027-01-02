"""knowledge-service v1.3 分析相关内部 API：Project Wiki / Knowledge Nomination / 消费观测。"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.principal import AuthorizationPolicy, PrincipalContext
from reqradar.knowledge_svc.errors import ForbiddenError, NotFoundError
from reqradar.knowledge_svc.wiki import service as wiki_service
from reqradar.knowledge_svc.wiki.models import KnowledgeNomination, ProjectWikiEntry
from services.knowledge.dependencies import get_policy, get_principal, get_session

router = APIRouter(tags=["analysis-knowledge-v13"])


class WikiUpsertRequest(BaseModel):
    project_id: str
    section: str = "general"
    key: str = ""
    content: str
    memory_type: str = "FACT"
    confidence: float = 0.5
    status: str = "ACTIVE"
    source_refs: list[Any] = Field(default_factory=list)
    conflicts_with: list[str] = Field(default_factory=list)
    supersedes: str | None = None
    created_by: str | None = None


class WikiSearchRequest(BaseModel):
    project_id: str
    section: str | None = None
    key: str | None = None
    keyword: str | None = None
    memory_type: str | None = None
    status: str | None = None
    include_history: bool = False
    min_confidence: float | None = None
    limit: int = 20


class NominationCreateRequest(BaseModel):
    project_id: str
    title: str
    content: str
    knowledge_type: str = "constraint"
    payload: dict[str, Any] = Field(default_factory=dict)
    source_type: str = "USER"
    session_id: str | None = None
    run_id: str | None = None
    actor: str | None = None
    source_refs: list[Any] = Field(default_factory=list)


class NominationSubmitRequest(BaseModel):
    approval_batch_id: str | None = None
    actor: str | None = None


class NominationProcessingRequest(BaseModel):
    stage: str
    status: str
    error: str | None = None
    approval_batch_id: str | None = None


class ConsumptionRequest(BaseModel):
    knowledge_id: str
    project_id: str
    session_id: str | None = None
    run_id: str | None = None
    consumer_type: str = "tool_return"


def _pid(value: str) -> UUID:
    try:
        return UUID(str(value))
    except (ValueError, TypeError) as exc:
        from reqradar.knowledge_svc.errors import UserInputError

        raise UserInputError("project_id 非法") from exc


@router.put("/wiki/entries")
async def upsert_wiki_entry(
    body: WikiUpsertRequest,
    principal: PrincipalContext = Depends(get_principal),
    policy: AuthorizationPolicy = Depends(get_policy),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    pid = _pid(body.project_id)
    policy.require_write(principal, pid)
    result = await wiki_service.upsert_project_wiki_entry(
        db, project_id=pid, section=body.section, key=body.key, content=body.content,
        memory_type=body.memory_type, confidence=body.confidence, status=body.status,
        source_refs=body.source_refs, created_by=body.created_by or principal.actor_id,
        supersedes=body.supersedes, conflicts_with=body.conflicts_with,
    )
    await db.commit()
    return result


@router.post("/wiki/search")
async def search_wiki(
    body: WikiSearchRequest,
    principal: PrincipalContext = Depends(get_principal),
    policy: AuthorizationPolicy = Depends(get_policy),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    pid = _pid(body.project_id)
    policy.require_project_view(principal, pid)
    hits = await wiki_service.search_project_wiki(
        db, project_id=pid, section=body.section, key=body.key, keyword=body.keyword,
        memory_type=body.memory_type, status=body.status, include_history=body.include_history,
        min_confidence=body.min_confidence, limit=body.limit,
    )
    return {"items": hits, "total": len(hits)}


@router.get("/wiki/entries/{entry_id}/revisions")
async def wiki_revisions(
    entry_id: str,
    project_id: str = Query(...),
    principal: PrincipalContext = Depends(get_principal),
    policy: AuthorizationPolicy = Depends(get_policy),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    pid = _pid(project_id)
    policy.require_project_view(principal, pid)
    try:
        entry = await db.get(ProjectWikiEntry, _pid(entry_id))
    except Exception:  # noqa: BLE001 - 非法 UUID 按不存在处理
        entry = None
    if entry is None:
        raise NotFoundError("Project Wiki 条目不存在", code="WIKI_ENTRY_NOT_FOUND")
    if entry.project_id != pid:
        raise ForbiddenError("Project Wiki 条目不属于该项目", code="PROJECT_FORBIDDEN")
    return {"items": await wiki_service.list_project_wiki_revisions(db, entry_id)}


@router.post("/nominations", status_code=201)
async def create_nomination(
    body: NominationCreateRequest,
    principal: PrincipalContext = Depends(get_principal),
    policy: AuthorizationPolicy = Depends(get_policy),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    pid = _pid(body.project_id)
    policy.require_write(principal, pid)
    result = await wiki_service.create_nomination(
        db, project_id=pid, title=body.title, content=body.content,
        knowledge_type=body.knowledge_type, payload=body.payload,
        source_type=body.source_type, session_id=body.session_id, run_id=body.run_id,
        actor=body.actor or principal.actor_id, source_refs=body.source_refs,
    )
    await db.commit()
    return result


@router.post("/nominations/{nomination_id}/submit")
async def submit_nomination(
    nomination_id: str,
    body: NominationSubmitRequest,
    principal: PrincipalContext = Depends(get_principal),
    policy: AuthorizationPolicy = Depends(get_policy),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    try:
        row = await db.get(KnowledgeNomination, _pid(nomination_id))
    except Exception:  # noqa: BLE001
        row = None
    if row is None:
        raise NotFoundError("提名不存在", code="NOMINATION_NOT_FOUND")
    policy.require_write(principal, row.project_id)
    try:
        result = await wiki_service.submit_nomination(
            db, nomination_id, approval_batch_id=body.approval_batch_id,
            actor=body.actor or principal.actor_id,
        )
    except wiki_service.WikiDomainError as exc:
        from reqradar.knowledge_svc.errors import ConflictError

        if exc.status_code == 409:
            raise ConflictError(exc.code, code=exc.code) from exc
        raise
    await db.commit()
    return result


@router.post("/nominations/{nomination_id}/processing")
async def update_nomination_processing(
    nomination_id: str,
    body: NominationProcessingRequest,
    principal: PrincipalContext = Depends(get_principal),
    policy: AuthorizationPolicy = Depends(get_policy),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    try:
        row = await db.get(KnowledgeNomination, _pid(nomination_id))
    except Exception:  # noqa: BLE001
        row = None
    if row is None:
        raise NotFoundError("提名不存在", code="NOMINATION_NOT_FOUND")
    policy.require_write(principal, row.project_id)
    result = await wiki_service.update_nomination_processing(
        db, nomination_id, stage=body.stage, status=body.status,
        error=body.error, approval_batch_id=body.approval_batch_id,
    )
    await db.commit()
    return result


@router.get("/nominations")
async def list_nominations(
    project_id: str = Query(...),
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    principal: PrincipalContext = Depends(get_principal),
    policy: AuthorizationPolicy = Depends(get_policy),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    pid = _pid(project_id)
    policy.require_project_view(principal, pid)
    return {"items": await wiki_service.list_nominations(db, pid, status=status, limit=limit)}


@router.post("/consumption")
async def record_consumption(
    body: ConsumptionRequest,
    principal: PrincipalContext = Depends(get_principal),
    policy: AuthorizationPolicy = Depends(get_policy),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    pid = _pid(body.project_id)
    policy.require_write(principal, pid)
    result = await wiki_service.record_knowledge_consumption(
        db, knowledge_id=body.knowledge_id, project_id=pid, session_id=body.session_id,
        run_id=body.run_id, consumer_type=body.consumer_type,
    )
    await db.commit()
    return result
