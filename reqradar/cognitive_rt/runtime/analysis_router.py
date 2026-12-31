"""cognitive-rt v1.3 分析内部 API 路由（仅路由装配；领域逻辑在 domain/harness/conversation/artifacts/finalization）。"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from reqradar.cognitive_rt.artifacts import service as artifact_service
from reqradar.cognitive_rt.artifacts import quality as quality_service
from reqradar.cognitive_rt.artifacts import template_registry
from reqradar.cognitive_rt.conversation.dispatcher import ActionDispatcher, DispatcherError
from reqradar.cognitive_rt.conversation.runtime import ConversationRuntime
from reqradar.cognitive_rt.domain import conversation as conv_service
from reqradar.cognitive_rt.domain import run as run_service
from reqradar.cognitive_rt.domain import session as session_service
from reqradar.cognitive_rt.domain.principal import Principal, PrincipalError
from reqradar.cognitive_rt.domain.principal import require_principal_from_headers
from reqradar.cognitive_rt.domain.state_machines import StateTransitionError
from reqradar.cognitive_rt.finalization import service as finalization_service
from reqradar.cognitive_rt.harness import recovery as recovery_service
from reqradar.cognitive_rt.harness.run_executor import RunExecutor
from reqradar.cognitive_rt.domain.models import (
    Artifact,
    ArtifactRevision,
    Finalization,
    Message,
    Notification,
    Run,
)
from reqradar.kernel.models import EvidenceRecord

router = APIRouter(prefix="/internal/v2/analysis", tags=["analysis-v13"])


class CreateSessionRequest(BaseModel):
    project_id: str
    title: str | None = None
    user_id: str | None = None
    input_snapshot: dict[str, Any] | None = None
    source_session_id: str | None = None
    source_artifact_revision_id: str | None = None
    initial_cognition_version: int = 0


class CreateMessageRequest(BaseModel):
    content: str = ""
    message_type: str = "TEXT"
    payload: dict[str, Any] = Field(default_factory=dict)
    role: str = "user"
    operation_id: str | None = None


class CreateRunRequest(BaseModel):
    run_type: str
    conversation_id: str | None = None
    triggered_by_message_id: str | None = None
    budget_override: dict[str, Any] | None = None
    agent_run_params: dict[str, Any] | None = None
    profile_snapshot: dict[str, Any] | None = None


class FinalizeRequest(BaseModel):
    reason: str = "user"


class RevisionCreateRequest(BaseModel):
    content: str
    expected_parent_revision_id: str | None = None
    created_by: str | None = None
    template_key: str | None = None
    template_version: str | None = None


class QualityOverrideRequest(BaseModel):
    reason: str


def _principal(request: Request, *, write: bool) -> Principal:
    try:
        return require_principal_from_headers(
            dict(request.headers),
            method=request.method,
            path=request.url.path,
            write=write,
        )
    except PrincipalError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"error": {"code": exc.code, "message": exc.message}},
        ) from exc


def _idem(request: Request, principal: Principal) -> str | None:
    return request.headers.get("Idempotency-Key") or principal.idempotency_key


def _session_factory(request: Request):
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise HTTPException(
            status_code=503,
            detail={"error": {"code": "DB_UNAVAILABLE", "message": "数据库会话工厂未初始化"}},
        )
    return factory


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, PrincipalError):
        return HTTPException(status_code=exc.status_code, detail={"error": {"code": exc.code, "message": exc.message}})
    if isinstance(exc, DispatcherError):
        return HTTPException(status_code=exc.status_code, detail={"error": {"code": exc.code, "message": str(exc)}})
    code = getattr(exc, "code", "DOMAIN_ERROR")
    status_code = getattr(exc, "status_code", 400)
    if isinstance(exc, StateTransitionError):
        status_code = 409
        code = getattr(exc, "code", "STATE_CONFLICT")
    return HTTPException(status_code=status_code, detail={"error": {"code": code, "message": str(exc)}})


def _default_tools_provider():
    return None


@router.post("/sessions", status_code=201)
async def create_session_v13(body: CreateSessionRequest, request: Request):
    principal = _principal(request, write=True)
    try:
        principal.ensure_project(body.project_id, write=True)
    except PrincipalError as exc:
        raise _http_error(exc) from exc
    factory = _session_factory(request)
    async with factory() as db:
        try:
            template = template_registry.resolve_template_for_run("FULL_ANALYSIS", body.input_snapshot)
            data = await session_service.create_session(
                db,
                project_id=body.project_id,
                user_id=principal.user_id,
                input_snapshot=body.input_snapshot,
                title=body.title,
                source_session_id=body.source_session_id,
                source_artifact_revision_id=body.source_artifact_revision_id,
                initial_cognition_version=body.initial_cognition_version,
                idempotency_key=_idem(request, principal),
                actor=principal.user_id,
            )
            await db.commit()
            data["template"] = template
            return data
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            raise _http_error(exc) from exc


@router.get("/sessions")
async def list_sessions_v13(
    request: Request,
    project_id: str | None = None,
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
):
    principal = _principal(request, write=False)
    effective_project = project_id or principal.project_id
    try:
        principal.ensure_project(effective_project, write=False)
    except PrincipalError as exc:
        raise _http_error(exc) from exc
    factory = _session_factory(request)
    async with factory() as db:
        items = await session_service.list_sessions(db, project_id=effective_project, status=status, limit=limit)
        return {"sessions": items, "items": items}


@router.get("/sessions/{session_id}")
async def get_session_v13(session_id: str, request: Request):
    principal = _principal(request, write=False)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            data = await session_service.get_session(db, session_id)
            principal.ensure_project(data["project_id"], write=False)
            conv = await conv_service.get_conversation_by_session(db, session_id)
            data["conversation"] = conv_service.conversation_to_dict(conv)
            data["input_snapshot"] = dict((data.get("config") or {}).get("input_snapshot") or {})
            data["artifacts"] = await artifact_service.list_artifacts(db, session_id)
            fin = await finalization_service.get_session_finalization(db, session_id)
            data["finalization"] = fin
            runs = (
                await db.execute(select(Run).where(Run.session_id == session_row_uuid(session_id)).order_by(Run.created_at.desc()))
            ).scalars().all()
            data["runs"] = [run_service.run_to_dict(r) for r in runs]
            return data
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


def session_row_uuid(session_id: str):
    from uuid import UUID

    return UUID(str(session_id))


@router.post("/sessions/{session_id}/cancel")
async def cancel_session_v13(session_id: str, request: Request):
    principal = _principal(request, write=True)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            data = await session_service.get_session(db, session_id)
            principal.ensure_project(data["project_id"], write=True)
            if data["status"] not in ("COMPLETED", "CANCELLED"):
                await session_service.transition_session(
                    db, session_id, "CANCELLED", reason="用户取消", actor=principal.user_id
                )
                active = await run_service.list_active_runs(db, session_id)
                for run in active:
                    await run_service.cancel_run(db, run.id, actor=principal.user_id)
                conv = await conv_service.get_conversation_by_session(db, session_id)
                if conv.status != "CLOSED":
                    if conv.status == "OPEN":
                        await conv_service.transition_conversation(db, conv.id, "CLOSING")
                    await conv_service.transition_conversation(db, conv.id, "CLOSED")
            await db.commit()
            return await session_service.get_session(db, session_id)
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            raise _http_error(exc) from exc


@router.post("/sessions/{session_id}/conversation/messages", status_code=201)
async def post_message_v13(session_id: str, body: CreateMessageRequest, request: Request):
    principal = _principal(request, write=True)
    factory = _session_factory(request)
    llm_call = getattr(request.app.state, "conversation_llm_call", None)
    async with factory() as db:
        try:
            sess = await session_service.get_session_row(db, session_id)
            principal.ensure_project(sess.project_id, write=True)
            conv = await conv_service.get_conversation_by_session(db, session_id)
            if llm_call is None:
                message = await conv_service.append_message(
                    db,
                    session=sess,
                    conversation=conv,
                    role=body.role,
                    content=body.content,
                    message_type=body.message_type,
                    payload=body.payload,
                    operation_id=body.operation_id,
                    created_by=principal.user_id,
                    idempotency_key=_idem(request, principal),
                )
                await db.commit()
                return message
            dispatcher = getattr(request.app.state, "conversation_dispatcher", None) or ActionDispatcher(
                finalize_trigger=lambda **kw: finalization_service.trigger_finalization(
                    kw["db"], kw["session_row"], actor=kw["principal"].user_id, idempotency_key=kw.get("idempotency_key")
                )
            )
            runtime = ConversationRuntime(
                llm_call=llm_call,
                dispatcher=dispatcher,
                intent_agent_config=getattr(request.app.state, "conversation_intent_agent", None),
                reply_agent_config=getattr(request.app.state, "conversation_reply_agent", None),
                confidence_threshold=float(getattr(request.app.state, "conversation_confidence_threshold", 0.7)),
            )
            result = await runtime.handle_message(
                db, session_row=sess, content=body.content, principal=principal,
                idempotency_key=_idem(request, principal), operation_id=body.operation_id,
                task_context=body.payload or {},
            )
            await db.commit()
            return result
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            raise _http_error(exc) from exc


@router.get("/sessions/{session_id}/conversation/messages")
async def list_messages_v13(
    session_id: str,
    request: Request,
    after_sequence: int = 0,
    limit: int = Query(default=200, ge=1, le=500),
):
    principal = _principal(request, write=False)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            sess = await session_service.get_session_row(db, session_id)
            principal.ensure_project(sess.project_id, write=False)
            return {"messages": await conv_service.list_messages(db, session_id, after_sequence=after_sequence, limit=limit)}
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


@router.post("/sessions/{session_id}/runs", status_code=201)
async def create_run_v13(session_id: str, body: CreateRunRequest, request: Request):
    principal = _principal(request, write=True)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            sess = await session_service.get_session_row(db, session_id)
            principal.ensure_project(sess.project_id, write=True)
            frozen = dict(body.profile_snapshot or {})
            if not frozen:
                from reqradar.llm import roles as llm_roles

                frozen = await llm_roles.build_run_snapshot(
                    db, run_type=body.run_type,
                    input_snapshot=dict((sess.config or {}).get("input_snapshot") or {}),
                    server_budget_override=body.budget_override,
                )
            elif not frozen.get("template"):
                frozen["template"] = template_registry.resolve_template_for_run(
                    body.run_type, dict((sess.config or {}).get("input_snapshot") or {})
                )
            data = await run_service.create_run(
                db,
                session_id=session_id,
                run_type=body.run_type,
                conversation_id=body.conversation_id,
                triggered_by_message_id=body.triggered_by_message_id,
                agent_run_params=body.agent_run_params,
                server_budget_override=body.budget_override,
                profile_snapshot=frozen,
                idempotency_key=_idem(request, principal),
                actor=principal.user_id,
            )
            from reqradar.cognitive_rt.harness import input_snapshot as input_snapshot_service

            snapshot = await input_snapshot_service.build_run_input_snapshot(
                db, run_id=data["id"], session_row=sess,
                project_wiki_search=getattr(request.app.state, "project_wiki_search", None),
            )
            data["input_snapshot"] = snapshot
            await db.commit()
            return data
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            raise _http_error(exc) from exc


@router.get("/sessions/{session_id}/runs")
async def list_runs_v13(session_id: str, request: Request):
    principal = _principal(request, write=False)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            sess = await session_service.get_session_row(db, session_id)
            principal.ensure_project(sess.project_id, write=False)
            rows = (
                await db.execute(select(Run).where(Run.session_id == sess.session_id).order_by(Run.created_at.desc()))
            ).scalars().all()
            return {"runs": [run_service.run_to_dict(r) for r in rows]}
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


@router.get("/sessions/{session_id}/evidence")
async def list_evidence_v13(
    session_id: str,
    request: Request,
    evidence_type: str | None = Query(default=None, alias="type"),
    status: str | None = Query(default=None),
    min_confidence: float | None = Query(default=None),
    context_kind: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    principal = _principal(request, write=False)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            sess = await session_service.get_session_row(db, session_id)
            principal.ensure_project(sess.project_id, write=False)
            stmt = select(EvidenceRecord).where(EvidenceRecord.session_id == sess.session_id)
            count_stmt = select(func.count()).select_from(EvidenceRecord).where(
                EvidenceRecord.session_id == sess.session_id
            )
            filters = []
            if evidence_type:
                filters.append(EvidenceRecord.type == evidence_type)
            if status:
                filters.append(EvidenceRecord.status == status)
            if min_confidence is not None:
                filters.append(EvidenceRecord.confidence_score >= float(min_confidence))
            if context_kind:
                filters.append(EvidenceRecord.source_context_kind == context_kind)
            for condition in filters:
                stmt = stmt.where(condition)
                count_stmt = count_stmt.where(condition)
            total = int((await db.execute(count_stmt)).scalar_one() or 0)
            rows = (
                await db.execute(
                    stmt.order_by(EvidenceRecord.created_at.asc()).offset(offset).limit(limit)
                )
            ).scalars().all()
            return {
                "items": [
                    {
                        "evidence_id": str(row.id),
                        "id": str(row.id),
                        "session_id": str(row.session_id),
                        "evidence_type": row.type,
                        "type": row.type,
                        "status": row.status,
                        "content": row.content,
                        "source_uri": row.source_uri,
                        "source": row.source_uri,
                        "confidence_score": row.confidence_score,
                        "confidence_level": row.confidence_level,
                        "confidence": row.confidence_level,
                        "verified_by": row.verified_by,
                        "created_at": row.created_at.isoformat() if row.created_at else None,
                    }
                    for row in rows
                ],
                "total": total,
                "limit": limit,
                "offset": offset,
            }
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


@router.get("/lookup/sessions/{session_id}")
async def lookup_session_project_v13(session_id: str, request: Request):
    factory = _session_factory(request)
    async with factory() as db:
        try:
            sess = await session_service.get_session_row(db, session_id)
            return {"session_id": str(sess.session_id), "project_id": str(sess.project_id) if sess.project_id else None}
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


@router.get("/lookup/artifacts/{artifact_id}")
async def lookup_artifact_project_v13(artifact_id: str, request: Request):
    factory = _session_factory(request)
    async with factory() as db:
        art = await db.get(Artifact, session_row_uuid(artifact_id))
        if art is None:
            raise HTTPException(status_code=404, detail={"error": {"code": "ARTIFACT_NOT_FOUND", "message": "Artifact 不存在"}})
        sess = await session_service.get_session_row(db, art.session_id)
        return {
            "artifact_id": str(art.id),
            "session_id": str(art.session_id),
            "project_id": str(sess.project_id) if sess.project_id else None,
        }


@router.get("/lookup/revisions/{revision_id}")
async def lookup_revision_project_v13(revision_id: str, request: Request):
    factory = _session_factory(request)
    async with factory() as db:
        rev = await db.get(ArtifactRevision, session_row_uuid(revision_id))
        if rev is None:
            raise HTTPException(status_code=404, detail={"error": {"code": "REVISION_NOT_FOUND", "message": "Revision 不存在"}})
        art = await db.get(Artifact, rev.artifact_id)
        sess = await session_service.get_session_row(db, art.session_id) if art else None
        return {
            "revision_id": str(rev.id),
            "artifact_id": str(rev.artifact_id),
            "session_id": str(art.session_id) if art else None,
            "project_id": str(sess.project_id) if sess and sess.project_id else None,
        }


@router.get("/sessions/{session_id}/inputs")
async def list_inputs_v13(session_id: str, request: Request):
    principal = _principal(request, write=False)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            sess = await session_service.get_session_row(db, session_id)
            principal.ensure_project(sess.project_id, write=False)
            return {"inputs": await conv_service.list_session_inputs(db, session_id)}
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


# ── Finalization ────────────────────────────────────────────────────────


@router.post("/sessions/{session_id}/finalize")
async def finalize_session_v13(session_id: str, request: Request, body: FinalizeRequest | None = None):
    principal = _principal(request, write=True)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            sess = await session_service.get_session_row(db, session_id)
            principal.ensure_project(sess.project_id, write=True)
            data = await finalization_service.trigger_finalization(
                db, sess, actor=principal.user_id,
                idempotency_key=_idem(request, principal),
                reason=(body.reason if body else "user"),
            )
            await db.commit()
            executor = getattr(request.app.state, "finalization_executor", None)
            if executor is not None and data.get("status") in ("PENDING", "FAILED"):
                res = executor(data["id"])
                if inspect.isawaitable(res):
                    task = asyncio.create_task(res)
                    tasks = getattr(request.app.state, "background_tasks", None)
                    if tasks is None:
                        tasks = set()
                        request.app.state.background_tasks = tasks
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)
            return data
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            raise _http_error(exc) from exc


@router.get("/sessions/{session_id}/finalization")
async def get_session_finalization_v13(session_id: str, request: Request):
    principal = _principal(request, write=False)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            sess = await session_service.get_session_row(db, session_id)
            principal.ensure_project(sess.project_id, write=False)
            return await finalization_service.get_session_finalization(db, session_id) or {"status": "NONE"}
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


@router.post("/finalizations/{finalization_id}/execute")
async def execute_finalization_v13(finalization_id: str, request: Request):
    principal = _principal(request, write=True)
    factory = _session_factory(request)
    async with factory() as db:
        fin = await db.get(Finalization, session_row_uuid(finalization_id))
        if fin is None:
            raise HTTPException(status_code=404, detail={"error": {"code": "FINALIZATION_NOT_FOUND", "message": "不存在"}})
        sess = await session_service.get_session_row(db, fin.session_id)
        principal.ensure_project(sess.project_id, write=True)
    try:
        return await finalization_service.execute_finalization(
            factory, finalization_id,
            project_wiki_processor=getattr(request.app.state, "project_wiki_processor", None),
            candidate_detector=getattr(request.app.state, "candidate_detector", None),
            usage_aggregator=getattr(request.app.state, "usage_aggregator", None),
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


# ── Artifacts / Revisions / Quality ────────────────────────────────────


@router.get("/sessions/{session_id}/artifacts")
async def list_artifacts_v13(session_id: str, request: Request):
    principal = _principal(request, write=False)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            sess = await session_service.get_session_row(db, session_id)
            principal.ensure_project(sess.project_id, write=False)
            return {"artifacts": await artifact_service.list_artifacts(db, session_id)}
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


@router.get("/artifacts/{artifact_id}/revisions")
async def list_revisions_v13(artifact_id: str, request: Request):
    principal = _principal(request, write=False)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            art = await db.get(Artifact, session_row_uuid(artifact_id))
            if art is None:
                raise artifact_service.ArtifactError("Artifact 不存在", code="ARTIFACT_NOT_FOUND", status_code=404)
            sess = await session_service.get_session_row(db, art.session_id)
            principal.ensure_project(sess.project_id, write=False)
            return {"revisions": await artifact_service.list_revisions(db, artifact_id)}
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


@router.post("/artifacts/{artifact_id}/revisions", status_code=201)
async def create_revision_v13(artifact_id: str, body: RevisionCreateRequest, request: Request):
    principal = _principal(request, write=True)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            art = await db.get(Artifact, session_row_uuid(artifact_id))
            if art is None:
                raise artifact_service.ArtifactError("Artifact 不存在", code="ARTIFACT_NOT_FOUND", status_code=404)
            sess = await session_service.get_session_row(db, art.session_id)
            principal.ensure_project(sess.project_id, write=True)
            template_key = body.template_key or ("PLAN" if art.artifact_type == "PLAN" else "REQUIREMENT_ANALYSIS")
            template = template_registry.get_template(template_key, body.template_version)
            content = body.content
            # 服务端规范化：忽略 Agent 声明统计并重算；缺必需字段直接拒绝
            from reqradar.cognitive_rt.artifacts.frontmatter import normalize_revision

            parsed = normalize_revision(
                content, template,
                server_fields={"revision_no": None, "source_run_id": None, "validation_status": "PENDING"},
            )
            rev = await artifact_service.create_revision(
                db, artifact_id=art.id, content=parsed["normalized_content"], session_row=sess,
                expected_parent_revision_id=body.expected_parent_revision_id,
                source_type="user_edit", created_by=body.created_by or principal.user_id,
                metadata={"frontmatter": parsed["frontmatter"], "stats": parsed["stats"], "warnings": parsed["warnings"]},
                template_key=template["template_key"], template_version=template["template_version"],
                idempotency_key=_idem(request, principal),
            )
            evaluation = await quality_service.evaluate_revision(
                db, rev["id"], template=template,
                llm_call=getattr(request.app.state, "semantic_review_llm_call", None),
            )
            await db.commit()
            return {"revision": rev, "quality": evaluation, "warnings": parsed["warnings"]}
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            raise _http_error(exc) from exc


@router.get("/internal/sessions/{session_id}/frozen-revision")
async def get_frozen_report_revision_internal(session_id: str, request: Request):
    """output-service 内部只读：取 Session 当前 REPORT 冻结 Revision。"""
    factory = _session_factory(request)
    async with factory() as db:
        try:
            report = (
                await db.execute(
                    select(Artifact).where(
                        Artifact.session_id == session_row_uuid(session_id),
                        Artifact.artifact_type == "REPORT",
                    )
                )
            ).scalar_one_or_none()
            if report is None or report.current_revision_id is None:
                raise artifact_service.ArtifactError("无 REPORT 产物", code="REPORT_MISSING", status_code=404)
            rev = await artifact_service.get_revision(db, report.current_revision_id)
            rev["artifact_status"] = report.status
            return rev
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


@router.get("/revisions/{revision_id}")
async def get_revision_v13(revision_id: str, request: Request):
    """服务间只读渲染入口（仅内部 API Key，无 principal 写入能力）。"""
    factory = _session_factory(request)
    async with factory() as db:
        try:
            rev = await artifact_service.get_revision(db, revision_id)
            art = await db.get(Artifact, session_row_uuid(rev["artifact_id"]))
            if art is not None:
                sess = await session_service.get_session_row(db, art.session_id)
                rev["project_id"] = str(sess.project_id) if sess.project_id else None
                rev["artifact_type"] = art.artifact_type
                rev["artifact_status"] = art.status
            return rev
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


@router.post("/revisions/{revision_id}/quality/deterministic")
async def deterministic_gate_v13(revision_id: str, request: Request):
    principal = _principal(request, write=True)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            rev = await db.get(ArtifactRevision, session_row_uuid(revision_id))
            if rev is None:
                raise artifact_service.ArtifactError("Revision 不存在", code="REVISION_NOT_FOUND", status_code=404)
            art = await db.get(Artifact, rev.artifact_id)
            sess = await session_service.get_session_row(db, art.session_id)
            principal.ensure_project(sess.project_id, write=True)
            template_key = rev.template_key or "REQUIREMENT_ANALYSIS"
            template = template_registry.get_template(template_key, rev.template_version)
            result = await quality_service.run_deterministic_gate(db, revision_id, template)
            await db.commit()
            return result
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            raise _http_error(exc) from exc


@router.post("/revisions/{revision_id}/quality/semantic")
async def semantic_gate_v13(revision_id: str, request: Request):
    principal = _principal(request, write=True)
    factory = _session_factory(request)
    llm_call = getattr(request.app.state, "semantic_review_llm_call", None)
    if llm_call is None:
        raise HTTPException(status_code=503, detail={"error": {"code": "REVIEW_LLM_UNAVAILABLE", "message": "语义审查未配置"}})
    async with factory() as db:
        try:
            rev = await db.get(ArtifactRevision, session_row_uuid(revision_id))
            if rev is None:
                raise artifact_service.ArtifactError("Revision 不存在", code="REVISION_NOT_FOUND", status_code=404)
            art = await db.get(Artifact, rev.artifact_id)
            sess = await session_service.get_session_row(db, art.session_id)
            principal.ensure_project(sess.project_id, write=True)
            template = template_registry.get_template(rev.template_key or "REQUIREMENT_ANALYSIS", rev.template_version)
            from reqradar.llm import roles as llm_roles

            resolved = await llm_roles.resolve_role_config(db, "review_quality")
            agent_cfg = (resolved or {}).get("agent") or {"system_prompt": quality_service.REVIEW_SYSTEM_PROMPT}
            model_meta = {
                "task_role": "review_quality",
                "agent_key": (resolved or {}).get("agent_key"),
                "agent_version": (resolved or {}).get("agent_version"),
                "model_role": (resolved or {}).get("model_role", "primary"),
                "requested_model_role": (resolved or {}).get("requested_model_role", "review"),
                "fallback_from": (resolved or {}).get("model_role_fallback_from"),
                "profile_id": (resolved or {}).get("profile_id"),
                "profile_version": (resolved or {}).get("profile_version"),
            }
            result = await quality_service.run_semantic_gate(
                db, revision_id, llm_call=llm_call, template=template,
                review_agent_config=agent_cfg, model_meta=model_meta,
            )
            await db.commit()
            return result
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            raise _http_error(exc) from exc


@router.post("/revisions/{revision_id}/quality/override")
async def override_gate_v13(revision_id: str, body: QualityOverrideRequest, request: Request):
    principal = _principal(request, write=True)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            rev = await db.get(ArtifactRevision, session_row_uuid(revision_id))
            if rev is None:
                raise artifact_service.ArtifactError("Revision 不存在", code="REVISION_NOT_FOUND", status_code=404)
            art = await db.get(Artifact, rev.artifact_id)
            sess = await session_service.get_session_row(db, art.session_id)
            principal.ensure_project(sess.project_id, write=True)
            if not principal.can_override_quality():
                raise PrincipalError("当前角色无权覆盖语义质量警告", code="FORBIDDEN", status_code=403)
            result = await quality_service.override_semantic_warning(
                db, revision_id=revision_id, actor=principal.user_id, reason=body.reason, project_id=sess.project_id
            )
            await db.commit()
            return result
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            raise _http_error(exc) from exc


@router.get("/revisions/{revision_id}/quality")
async def list_quality_v13(revision_id: str, request: Request):
    principal = _principal(request, write=False)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            from reqradar.cognitive_rt.domain.models import QualityCheck

            rev = await db.get(ArtifactRevision, session_row_uuid(revision_id))
            if rev is None:
                raise artifact_service.ArtifactError("Revision 不存在", code="REVISION_NOT_FOUND", status_code=404)
            art = await db.get(Artifact, rev.artifact_id)
            sess = await session_service.get_session_row(db, art.session_id)
            principal.ensure_project(sess.project_id, write=False)
            rows = (
                await db.execute(
                    select(QualityCheck).where(QualityCheck.revision_id == rev.id).order_by(QualityCheck.created_at.asc())
                )
            ).scalars().all()
            return {
                "checks": [
                    {
                        "id": str(c.id), "layer": c.layer, "status": c.status, "findings": list(c.findings or []),
                        "model_meta": dict(c.model_meta or {}), "created_at": c.created_at.isoformat() if c.created_at else None,
                    }
                    for c in rows
                ],
                "quality_status": rev.quality_status,
            }
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


# ── Run execute / resume / recovery ────────────────────────────────────


@router.post("/runs/{run_id}/execute")
async def execute_run_v13(run_id: str, request: Request):
    principal = _principal(request, write=True)
    factory = _session_factory(request)
    async with factory() as db:
        run = await run_service.get_run_row(db, run_id)
        sess = await session_service.get_session_row(db, run.session_id)
        principal.ensure_project(sess.project_id, write=True)
    llm_call = getattr(request.app.state, "run_llm_call", None)
    if llm_call is None:
        raise HTTPException(status_code=503, detail={"error": {"code": "LLM_UNAVAILABLE", "message": "Run 执行模型未配置"}})
    executor = RunExecutor(
        factory, llm_call=llm_call,
        tool_executor=getattr(request.app.state, "tool_executor", None),
        report_hook=getattr(request.app.state, "report_hook", None),
    )
    try:
        return await executor.execute(run_id, resume=True)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@router.post("/runs/{run_id}/cancel")
async def cancel_run_v13(run_id: str, request: Request):
    principal = _principal(request, write=True)
    factory = _session_factory(request)
    async with factory() as db:
        try:
            run = await run_service.get_run_row(db, run_id)
            sess = await session_service.get_session_row(db, run.session_id)
            principal.ensure_project(sess.project_id, write=True)
            data = await run_service.cancel_run(db, run_id, actor=principal.user_id)
            await db.commit()
            return data
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            raise _http_error(exc) from exc


@router.post("/recovery/runs")
async def recover_runs_v13(request: Request):
    principal = _principal(request, write=True)
    factory = _session_factory(request)
    async with factory() as db:
        result = await recovery_service.recover_expired_runs(db)
        await db.commit()
        return result


# ── SSE 流（持久化 Message 补发 + 当前 Run 状态） ─────────────────────


@router.get("/sessions/{session_id}/stream")
async def stream_v13(
    session_id: str,
    request: Request,
    last_event_id: int | None = Query(default=None),
    follow: bool = Query(default=False),
):
    principal = _principal(request, write=False)
    factory = _session_factory(request)
    async with factory() as db:
        sess = await session_service.get_session_row(db, session_id)
        principal.ensure_project(sess.project_id, write=False)
    header_last = request.headers.get("Last-Event-ID")
    if last_event_id is None and header_last:
        try:
            last_event_id = int(header_last)
        except ValueError:
            last_event_id = None
    after = int(last_event_id or 0)

    async def event_gen():
        nonlocal after
        sent_empty = 0
        while True:
            if await request.is_disconnected():
                break
            async with factory() as db:
                msgs = await conv_service.list_messages(db, session_id, after_sequence=after, limit=200)
                runs = (
                    await db.execute(select(Run).where(Run.session_id == session_row_uuid(session_id)).order_by(Run.created_at.desc()).limit(1))
                ).scalars().first()
                run_payload = run_service.run_to_dict(runs) if runs else None
            if msgs:
                for m in msgs:
                    after = int(m["sequence"])
                    yield f"id: {m['sequence']}\nevent: {m['message_type']}\ndata: {json.dumps(m, ensure_ascii=False)}\n\n"
                sent_empty = 0
                if not follow:
                    yield f"event: RUN_STATE\ndata: {json.dumps({'type': 'RUN_STATE', 'run': run_payload}, ensure_ascii=False)}\n\n"
                    break
            else:
                sent_empty += 1
                if sent_empty == 1:
                    yield f"event: RUN_STATE\ndata: {json.dumps({'type': 'RUN_STATE', 'run': run_payload}, ensure_ascii=False)}\n\n"
                if not follow:
                    break
                yield ": heartbeat\n\n"
                await asyncio.sleep(1.0)
                continue
            if not follow:
                break

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ── Notifications ──────────────────────────────────────────────────────


@router.get("/notifications")
async def list_notifications_v13(
    request: Request,
    unread_only: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
):
    principal = _principal(request, write=False)
    factory = _session_factory(request)
    async with factory() as db:
        stmt = select(Notification).order_by(Notification.created_at.desc()).limit(limit)
        if principal.user_id:
            stmt = stmt.where(Notification.recipient_user_id == str(principal.user_id))
        if unread_only:
            stmt = stmt.where(Notification.read_at.is_(None))
        rows = (await db.execute(stmt)).scalars().all()
        return {
            "notifications": [
                {
                    "notification_id": str(n.notification_id),
                    "recipient_user_id": n.recipient_user_id,
                    "project_id": str(n.project_id) if n.project_id else None,
                    "session_id": str(n.session_id) if n.session_id else None,
                    "run_id": str(n.run_id) if n.run_id else None,
                    "notification_type": n.notification_type,
                    "payload": dict(n.payload or {}),
                    "created_at": n.created_at.isoformat() if n.created_at else None,
                    "read_at": n.read_at.isoformat() if n.read_at else None,
                    "action_required": bool(n.action_required),
                }
                for n in rows
            ]
        }


@router.post("/notifications/{notification_id}/read")
async def read_notification_v13(notification_id: str, request: Request):
    principal = _principal(request, write=True)
    factory = _session_factory(request)
    async with factory() as db:
        row = await db.get(Notification, session_row_uuid(notification_id))
        if row is None:
            raise HTTPException(status_code=404, detail={"error": {"code": "NOTIFICATION_NOT_FOUND", "message": "不存在"}})
        from datetime import UTC, datetime

        row.read_at = row.read_at or datetime.now(UTC)
        await db.commit()
        return {"notification_id": str(row.notification_id), "read_at": row.read_at.isoformat()}
