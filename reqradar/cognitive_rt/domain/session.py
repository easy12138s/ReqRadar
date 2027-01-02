"""Session 领域服务：创建（含不可变输入快照）、状态机转换、只读约束。"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.domain.audit import idempotent, write_audit
from reqradar.cognitive_rt.domain.enums import AnalysisSessionStatus as SS, ConversationStatus
from reqradar.cognitive_rt.domain.models import Conversation, SessionInput
from reqradar.cognitive_rt.domain.state_machines import (
    SESSION_TRANSITIONS,
    StateTransitionError,
    assert_session_writable,
    assert_transition,
    is_session_read_only,
)
from reqradar.kernel.models import CognitiveSession


class SessionNotFoundError(LookupError):
    code = "SESSION_NOT_FOUND"
    status_code = 404


def _uuid(v: Any) -> UUID:
    if isinstance(v, UUID):
        return v
    return UUID(str(v))


def _iso(v: datetime | None) -> str | None:
    if v is None:
        return None
    if v.tzinfo is None:
        v = v.replace(tzinfo=UTC)
    return v.isoformat()


def build_input_snapshot(
    *,
    requirement_inputs: list[dict[str, Any]] | None = None,
    requirement_text: str = "",
    attachments: list[dict[str, Any]] | None = None,
    raw_context_ids: list[Any] | None = None,
    analysis_focus: str = "",
    depth: str = "standard",
    source_session_id: str | None = None,
    source_artifact_revision_id: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    snapshot = {
        "schema_version": "v1",
        "requirement_inputs": copy.deepcopy(list(requirement_inputs or [])),
        "requirement_text": str(requirement_text or ""),
        "attachments": copy.deepcopy(list(attachments or [])),
        "raw_context_ids": copy.deepcopy(list(raw_context_ids or [])),
        "analysis_focus": str(analysis_focus or ""),
        "depth": str(depth or "standard"),
        "source_session_id": str(source_session_id) if source_session_id else None,
        "source_artifact_revision_id": str(source_artifact_revision_id) if source_artifact_revision_id else None,
    }
    if extra:
        snapshot.update(copy.deepcopy(extra))
    # 深拷贝一次确保调用方后续修改不影响快照
    return json.loads(json.dumps(snapshot, ensure_ascii=False, default=str))


def session_to_dict(row: CognitiveSession) -> dict[str, Any]:
    return {
        "session_id": str(row.session_id),
        "project_id": str(row.project_id) if row.project_id else None,
        "user_id": str(row.user_id) if row.user_id else None,
        "status": row.status,
        "title": row.title,
        "config": dict(row.config or {}),
        "state": dict(row.state or {}),
        "source_session_id": str(row.source_session_id) if row.source_session_id else None,
        "source_artifact_revision_id": (
            str(row.source_artifact_revision_id) if row.source_artifact_revision_id else None
        ),
        "initial_cognition_version": int(row.initial_cognition_version or 0),
        "schema_version": row.schema_version,
        "error_message": row.error_message,
        "total_reasoning_steps": int(row.total_reasoning_steps or 0),
        "total_tool_calls": int(row.total_tool_calls or 0),
        "last_checkpoint_version": int(row.last_checkpoint_version or 0),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
        "reviewable_at": _iso(row.reviewable_at),
        "finalization_started_at": _iso(row.finalization_started_at),
        "completed_at": _iso(row.completed_at),
        "cancelled_at": _iso(row.cancelled_at),
        "status_history": list(row.status_history or []),
    }


async def get_session_row(db: AsyncSession, session_id: Any) -> CognitiveSession:
    row = await db.get(CognitiveSession, _uuid(session_id))
    if row is None:
        raise SessionNotFoundError(f"Session 不存在: {session_id}")
    return row


async def get_session(db: AsyncSession, session_id: Any) -> dict[str, Any]:
    return session_to_dict(await get_session_row(db, session_id))


def default_session_title(snapshot: dict[str, Any], title: str | None) -> str:
    if title and title.strip() and title.strip() not in ("未命名分析", "未命名会话"):
        return title.strip()[:255]
    for candidate in (snapshot.get("analysis_focus"), snapshot.get("requirement_text")):
        text = str(candidate or "").strip()
        if text:
            first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), text)
            return first_line[:60]
    inputs = snapshot.get("requirement_inputs")
    if isinstance(inputs, list) and inputs:
        first = inputs[0]
        label = str(first.get("title") or first.get("name") or "").strip() if isinstance(first, dict) else ""
        if label:
            return f"分析：{label}"[:60]
    return title or "基于来源材料的分析"


async def list_sessions(
    db: AsyncSession,
    *,
    project_id: Any | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    items, _ = await list_sessions_page(db, project_id=project_id, status=status, limit=limit)
    return items


async def list_sessions_page(
    db: AsyncSession,
    *,
    project_id: Any | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    stmt = select(CognitiveSession)
    if project_id:
        stmt = stmt.where(CognitiveSession.project_id == _uuid(project_id))
    statuses = [s.strip() for s in str(status or "").split(",") if s.strip()]
    if statuses:
        stmt = stmt.where(CognitiveSession.status.in_(statuses))
    keyword = str(q or "").strip()
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                CognitiveSession.title.ilike(like),
                CognitiveSession.config["input_snapshot"]["requirement_text"].as_string().ilike(like),
                CognitiveSession.config["input_snapshot"]["analysis_focus"].as_string().ilike(like),
            )
        )
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one() or 0)
    stmt = stmt.order_by(CognitiveSession.updated_at.desc(), CognitiveSession.created_at.desc()).offset(max(0, int(offset))).limit(int(limit))
    rows = (await db.execute(stmt)).scalars().all()
    items = []
    for r in rows:
        data = session_to_dict(r)
        snapshot = dict((data.get("config") or {}).get("input_snapshot") or {})
        data["input_snapshot"] = snapshot
        data["requirement_text"] = str(snapshot.get("requirement_text") or "")
        items.append(data)
    return items, total


async def create_session(
    db: AsyncSession,
    *,
    project_id: Any,
    user_id: Any,
    input_snapshot: dict[str, Any] | None = None,
    title: str | None = None,
    source_session_id: Any | None = None,
    source_artifact_revision_id: Any | None = None,
    initial_cognition_version: int = 0,
    idempotency_key: str | None = None,
    actor: str | None = None,
    activate: bool = True,
) -> dict[str, Any]:
    project_uuid = _uuid(project_id)
    user_uuid = None
    if user_id not in (None, "", "system"):
        try:
            candidate = _uuid(user_id)
        except (ValueError, TypeError):
            candidate = None
        if candidate is not None:
            from reqradar.kernel.models import User

            if await db.get(User, candidate) is not None:
                user_uuid = candidate
    snapshot = build_input_snapshot(**(input_snapshot or {}))

    async def _do() -> dict[str, Any]:
        now = datetime.now(UTC)
        session_id = uuid4()
        row = CognitiveSession(
            session_id=session_id,
            project_id=project_uuid,
            user_id=user_uuid,
            status=SS.CREATED.value,
            title=default_session_title(snapshot, title),
            source_session_id=_uuid(source_session_id) if source_session_id else None,
            source_artifact_revision_id=(
                _uuid(source_artifact_revision_id) if source_artifact_revision_id else None
            ),
            initial_cognition_version=int(initial_cognition_version or 0),
            schema_version="v1",
            config={"input_snapshot": snapshot, "requirement_text": snapshot.get("requirement_text", "")},
            state={},
            status_history=[
                {"from": None, "to": SS.CREATED.value, "timestamp": now.isoformat(), "reason": "创建"}
            ],
            created_at=now,
            updated_at=now,
            started_at=now if activate else None,
        )
        db.add(row)
        await db.flush()
        conversation = Conversation(
            id=uuid4(),
            session_id=session_id,
            project_id=project_uuid,
            status=ConversationStatus.OPEN.value,
            created_at=now,
        )
        db.add(conversation)
        db.add(
            SessionInput(
                id=uuid4(),
                session_id=session_id,
                input_type="initial",
                content=str(snapshot.get("requirement_text") or ""),
                structured_data=snapshot,
                created_by=str(user_id or actor or "system"),
                created_at=now,
            )
        )
        await db.flush()
        if activate:
            assert_transition(SS.CREATED, SS.ACTIVE, SESSION_TRANSITIONS, entity="Session")
            row.status = SS.ACTIVE.value
            row.status_history = [
                *list(row.status_history or []),
                {"from": SS.CREATED.value, "to": SS.ACTIVE.value, "timestamp": now.isoformat(), "reason": "初始化完成"},
            ]
            await db.flush()
        await write_audit(
            db,
            actor=str(actor or user_id or "system"),
            action="session.create",
            target_type="session",
            target_id=session_id,
            project_id=project_uuid,
            session_id=session_id,
            idempotency_key=idempotency_key,
            context={"source_session_id": str(source_session_id) if source_session_id else None},
        )
        return {
            **session_to_dict(row),
            "conversation_id": str(conversation.id),
            "conversation_status": conversation.status,
            "input_snapshot": snapshot,
        }

    result, _ = await idempotent(
        db,
        scope="session.create",
        key=idempotency_key,
        payload={
            "project_id": str(project_id),
            "user_id": str(user_id or ""),
            "title": title,
            "input_snapshot": snapshot,
        },
        action=_do,
    )
    return result


async def transition_session(
    db: AsyncSession,
    session_id: Any,
    target: str,
    *,
    reason: str = "",
    error_message: str | None = None,
    actor: str | None = None,
) -> dict[str, Any]:
    row = await get_session_row(db, session_id)
    target_value = target.value if hasattr(target, "value") else str(target)
    assert_transition(row.status, target_value, SESSION_TRANSITIONS, entity="Session")
    if row.status == target_value:
        return session_to_dict(row)
    now = datetime.now(UTC)
    row.status_history = [
        *list(row.status_history or []),
        {"from": row.status, "to": target_value, "timestamp": now.isoformat(), "reason": reason},
    ]
    row.status = target_value
    row.updated_at = now
    if target_value == SS.REVIEWABLE.value:
        row.reviewable_at = now
    if target_value == SS.FINALIZING.value:
        row.finalization_started_at = now
    if target_value == SS.COMPLETED.value:
        row.completed_at = now
        row.finished_at = now
    if target_value == SS.CANCELLED.value:
        row.cancelled_at = now
        row.finished_at = now
    if error_message:
        row.error_message = error_message
    await db.flush()
    await write_audit(
        db,
        actor=str(actor or "system"),
        action="session.transition",
        target_type="session",
        target_id=session_id,
        project_id=row.project_id,
        session_id=session_id,
        context={"from": row.status_history[-1].get("from"), "to": target_value, "reason": reason},
    )
    return session_to_dict(row)


def ensure_session_writable(row: CognitiveSession, *, action: str = "写入") -> None:
    assert_session_writable(row.status, action=action)


__all__ = [
    "SessionNotFoundError",
    "build_input_snapshot",
    "create_session",
    "ensure_session_writable",
    "get_session",
    "get_session_row",
    "is_session_read_only",
    "list_sessions",
    "session_to_dict",
    "transition_session",
]
