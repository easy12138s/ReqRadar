"""cognitive-rt v1.3 分析内部 API 路由（仅路由装配；领域逻辑在 domain/harness/conversation）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from reqradar.cognitive_rt.domain import conversation as conv_service
from reqradar.cognitive_rt.domain import run as run_service
from reqradar.cognitive_rt.domain import session as session_service
from reqradar.cognitive_rt.domain.principal import Principal, PrincipalError
from reqradar.cognitive_rt.domain.principal import require_principal_from_headers
from reqradar.cognitive_rt.domain.state_machines import StateTransitionError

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
    code = getattr(exc, "code", "DOMAIN_ERROR")
    status_code = getattr(exc, "status_code", 400)
    if isinstance(exc, StateTransitionError):
        status_code = 409
        code = getattr(exc, "code", "STATE_CONFLICT")
    return HTTPException(status_code=status_code, detail={"error": {"code": code, "message": str(exc)}})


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
            return data
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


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
    async with factory() as db:
        try:
            sess = await session_service.get_session_row(db, session_id)
            principal.ensure_project(sess.project_id, write=True)
            conv = await conv_service.get_conversation_by_session(db, session_id)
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
            data = await run_service.create_run(
                db,
                session_id=session_id,
                run_type=body.run_type,
                conversation_id=body.conversation_id,
                triggered_by_message_id=body.triggered_by_message_id,
                agent_run_params=body.agent_run_params,
                server_budget_override=body.budget_override,
                idempotency_key=_idem(request, principal),
                actor=principal.user_id,
            )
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
            from sqlalchemy import select

            from reqradar.cognitive_rt.domain.models import Run

            rows = (
                await db.execute(select(Run).where(Run.session_id == sess.session_id).order_by(Run.created_at.desc()))
            ).scalars().all()
            return {"runs": [run_service.run_to_dict(r) for r in rows]}
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc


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
