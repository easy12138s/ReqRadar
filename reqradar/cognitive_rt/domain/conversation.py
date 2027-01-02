"""Conversation / Message / SessionInput 领域服务（1:1、单调 sequence、只读强制）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.domain.audit import idempotent, write_audit
from reqradar.cognitive_rt.domain.enums import ConversationStatus, MessageType
from reqradar.cognitive_rt.domain.models import Conversation, Message, SessionInput
from reqradar.cognitive_rt.domain.session import ensure_session_writable, get_session_row
from reqradar.cognitive_rt.domain.state_machines import CONVERSATION_TRANSITIONS, assert_transition
from reqradar.kernel.models import CognitiveSession


class ConversationError(Exception):
    def __init__(self, message: str, *, code: str = "CONVERSATION_ERROR", status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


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


def conversation_to_dict(row: Conversation) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "session_id": str(row.session_id),
        "project_id": str(row.project_id) if row.project_id else None,
        "status": row.status,
        "created_at": _iso(row.created_at),
        "closed_at": _iso(row.closed_at),
    }


def message_to_dict(row: Message) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "conversation_id": str(row.conversation_id),
        "session_id": str(row.session_id),
        "sequence": int(row.sequence),
        "role": row.role,
        "message_type": row.message_type,
        "content": row.content,
        "payload": dict(row.payload or {}),
        "payload_schema_version": row.payload_schema_version,
        "operation_id": row.operation_id,
        "run_id": str(row.run_id) if row.run_id else None,
        "artifact_refs": list(row.artifact_refs or []),
        "status": row.status,
        "created_at": _iso(row.created_at),
    }


def session_input_to_dict(row: SessionInput) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "session_id": str(row.session_id),
        "message_id": str(row.message_id) if row.message_id else None,
        "run_id": str(row.run_id) if row.run_id else None,
        "input_type": row.input_type,
        "content": row.content,
        "structured_data": dict(row.structured_data or {}),
        "created_by": row.created_by,
        "created_at": _iso(row.created_at),
    }


async def get_conversation_by_session(db: AsyncSession, session_id: Any) -> Conversation:
    row = (
        await db.execute(select(Conversation).where(Conversation.session_id == _uuid(session_id)))
    ).scalar_one_or_none()
    if row is None:
        raise ConversationError("Conversation 不存在", code="CONVERSATION_NOT_FOUND", status_code=404)
    return row


async def ensure_conversation_for_session(db: AsyncSession, session_row: CognitiveSession) -> Conversation:
    """历史/外部路径创建的 Session 可能缺少 1:1 Conversation 行，读取或发消息前幂等补齐。"""
    existing = (
        await db.execute(select(Conversation).where(Conversation.session_id == session_row.session_id))
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    now = datetime.now(UTC)
    closed = str(session_row.status or "") in ("COMPLETED", "CANCELLED")
    row = Conversation(
        id=uuid4(),
        session_id=session_row.session_id,
        project_id=session_row.project_id,
        status=ConversationStatus.CLOSED.value if closed else ConversationStatus.OPEN.value,
        created_at=now,
        closed_at=now if closed else None,
    )
    db.add(row)
    await db.flush()
    return row


async def create_conversation(db: AsyncSession, session_id: Any, project_id: Any) -> dict[str, Any]:
    session_uuid = _uuid(session_id)
    existing = (
        await db.execute(select(Conversation).where(Conversation.session_id == session_uuid))
    ).scalar_one_or_none()
    if existing is not None:
        raise ConversationError("Session 已存在唯一 Conversation", code="CONVERSATION_EXISTS", status_code=409)
    row = Conversation(
        id=uuid4(),
        session_id=session_uuid,
        project_id=_uuid(project_id),
        status=ConversationStatus.OPEN.value,
    )
    db.add(row)
    await db.flush()
    return conversation_to_dict(row)


async def transition_conversation(
    db: AsyncSession, conversation_id: Any, target: str
) -> dict[str, Any]:
    row = await db.get(Conversation, _uuid(conversation_id))
    if row is None:
        raise ConversationError("Conversation 不存在", code="CONVERSATION_NOT_FOUND", status_code=404)
    assert_transition(row.status, target, CONVERSATION_TRANSITIONS, entity="Conversation")
    if row.status != target:
        row.status = target
        if target == ConversationStatus.CLOSED.value:
            row.closed_at = datetime.now(UTC)
        await db.flush()
    return conversation_to_dict(row)


async def close_conversation_for_session(db: AsyncSession, session_id: Any) -> dict[str, Any]:
    conv = await get_conversation_by_session(db, session_id)
    if conv.status == ConversationStatus.CLOSED.value:
        return conversation_to_dict(conv)
    conv.status = ConversationStatus.CLOSED.value
    conv.closed_at = datetime.now(UTC)
    await db.flush()
    return conversation_to_dict(conv)


async def append_message(
    db: AsyncSession,
    *,
    session: CognitiveSession,
    conversation: Conversation,
    role: str,
    content: str = "",
    message_type: str = MessageType.TEXT.value,
    payload: dict[str, Any] | None = None,
    payload_schema_version: str = "v1",
    operation_id: str | None = None,
    run_id: Any | None = None,
    artifact_refs: list[Any] | None = None,
    status: str = "DONE",
    created_by: str | None = None,
    idempotency_key: str | None = None,
    return_replayed: bool = False,
) -> Any:
    ensure_session_writable(session, action="发送消息")
    if conversation.status != ConversationStatus.OPEN.value:
        raise ConversationError(
            f"Conversation 状态为 {conversation.status}，拒绝写入", code="SESSION_READ_ONLY", status_code=409
        )
    if message_type not in {m.value for m in MessageType}:
        raise ConversationError(f"未知消息类型: {message_type}", code="VALIDATION_ERROR", status_code=422)
    from reqradar.cognitive_rt.domain.message_schema import (
        MessageSchemaError,
        validate_message_payload,
    )

    try:
        payload = validate_message_payload(
            message_type, payload, schema_version=payload_schema_version
        )
    except MessageSchemaError as exc:
        raise ConversationError(str(exc), code="VALIDATION_ERROR", status_code=422) from exc

    async def _do() -> dict[str, Any]:
        # 锁住 Conversation 行，串行化同一会话的 sequence 分配，避免并发插入撞唯一约束。
        await db.execute(
            select(Conversation.id).where(Conversation.id == conversation.id).with_for_update()
        )
        max_seq = (
            await db.execute(
                select(func.coalesce(func.max(Message.sequence), 0)).where(
                    Message.conversation_id == conversation.id
                )
            )
        ).scalar_one()
        now = datetime.now(UTC)
        row = Message(
            id=uuid4(),
            conversation_id=conversation.id,
            session_id=session.session_id,
            sequence=int(max_seq) + 1,
            role=role,
            message_type=message_type,
            content=str(content or ""),
            payload=dict(payload or {}),
            payload_schema_version=payload_schema_version,
            operation_id=operation_id,
            run_id=_uuid(run_id) if run_id else None,
            artifact_refs=list(artifact_refs or []),
            status=status,
            created_at=now,
        )
        db.add(row)
        await db.flush()
        await write_audit(
            db,
            actor=str(created_by or "system"),
            action="message.create",
            target_type="message",
            target_id=row.id,
            project_id=session.project_id,
            session_id=session.session_id,
            idempotency_key=idempotency_key,
            context={"role": role, "message_type": message_type, "operation_id": operation_id},
        )
        return message_to_dict(row)

    result, replayed = await idempotent(
        db,
        scope="message.create",
        key=idempotency_key,
        payload={
            "session_id": str(session.session_id),
            "role": role,
            "content": content,
            "message_type": message_type,
            "payload": payload or {},
            "operation_id": operation_id,
        },
        action=_do,
    )
    if return_replayed:
        return result, replayed
    return result


async def list_messages(
    db: AsyncSession, session_id: Any, *, after_sequence: int = 0, limit: int = 200
) -> list[dict[str, Any]]:
    conv = await get_conversation_by_session(db, session_id)
    stmt = (
        select(Message)
        .where(Message.conversation_id == conv.id, Message.sequence > int(after_sequence))
        .order_by(Message.sequence.asc())
        .limit(int(limit))
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [message_to_dict(r) for r in rows]


async def save_session_input(
    db: AsyncSession,
    *,
    session: CognitiveSession,
    content: str,
    input_type: str = "supplement",
    message_id: Any | None = None,
    run_id: Any | None = None,
    structured_data: dict[str, Any] | None = None,
    created_by: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    ensure_session_writable(session, action="保存 SessionInput")

    async def _do() -> dict[str, Any]:
        row = SessionInput(
            id=uuid4(),
            session_id=session.session_id,
            message_id=_uuid(message_id) if message_id else None,
            run_id=_uuid(run_id) if run_id else None,
            input_type=input_type,
            content=str(content or ""),
            structured_data=dict(structured_data or {}),
            created_by=created_by,
            created_at=datetime.now(UTC),
        )
        db.add(row)
        await db.flush()
        await write_audit(
            db,
            actor=str(created_by or "system"),
            action="session_input.create",
            target_type="session_input",
            target_id=row.id,
            project_id=session.project_id,
            session_id=session.session_id,
            idempotency_key=idempotency_key,
        )
        return session_input_to_dict(row)

    result, _ = await idempotent(
        db,
        scope="session_input.create",
        key=idempotency_key,
        payload={
            "session_id": str(session.session_id),
            "content": content,
            "input_type": input_type,
            "run_id": str(run_id or ""),
        },
        action=_do,
    )
    return result


async def list_session_inputs(db: AsyncSession, session_id: Any) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(SessionInput)
            .where(SessionInput.session_id == _uuid(session_id))
            .order_by(SessionInput.created_at.asc())
        )
    ).scalars().all()
    return [session_input_to_dict(r) for r in rows]
