"""Conversation Runtime：两步调用（intent → Dispatcher 校验 → reply）与消息持久化。"""

from __future__ import annotations

import inspect
import json
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.conversation.context_builder import ConversationContextBuilder
from reqradar.cognitive_rt.conversation.dispatcher import ActionDispatcher, DispatcherError
from reqradar.cognitive_rt.conversation.intent_schema import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    IntentParseError,
    parse_intent_response,
)
from reqradar.cognitive_rt.domain import conversation as conv_service
from reqradar.cognitive_rt.domain import session as session_service
from reqradar.cognitive_rt.domain.audit import write_audit
from reqradar.cognitive_rt.domain.models import IdempotencyKey, Message
from reqradar.cognitive_rt.domain.enums import (
    Intent,
    MessageType,
)
from reqradar.cognitive_rt.domain.principal import Principal
from reqradar.cognitive_rt.domain.session import ensure_session_writable
from reqradar.cognitive_rt.prompts.assembler import PromptAssembler
from reqradar.kernel.models import CognitiveSession


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def _find_assistant_reply(db: AsyncSession, conversation_id: Any, after_sequence: int) -> dict[str, Any] | None:
    row = (
        await db.execute(
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.sequence > after_sequence,
                Message.role == "assistant",
            )
            .order_by(Message.sequence.asc())
            .limit(1)
        )
    ).scalars().first()
    return conv_service.message_to_dict(row) if row is not None else None


class ConversationRuntime:
    def __init__(
        self,
        *,
        llm_call: Callable[..., Any],
        dispatcher: ActionDispatcher | None = None,
        context_builder: ConversationContextBuilder | None = None,
        assembler: PromptAssembler | None = None,
        intent_agent_config: dict[str, Any] | None = None,
        reply_agent_config: dict[str, Any] | None = None,
        confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    ) -> None:
        self._llm_call = llm_call
        self._dispatcher = dispatcher or ActionDispatcher()
        self._context_builder = context_builder or ConversationContextBuilder()
        self._assembler = assembler or PromptAssembler()
        self._intent_agent = dict(intent_agent_config or {"system_prompt": "你负责识别用户意图并输出严格 JSON。"})
        self._reply_agent = dict(reply_agent_config or {"system_prompt": "你负责基于后端执行结果简洁回复用户。"})
        self._threshold = float(confidence_threshold)

    async def handle_message(
        self,
        db: AsyncSession,
        *,
        session_row: CognitiveSession,
        content: str,
        principal: Principal,
        idempotency_key: str | None = None,
        operation_id: str | None = None,
        task_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        # 只读/关闭状态在入口即拒绝消息写入
        ensure_session_writable(session_row, action="发送消息")
        try:
            principal.ensure_project(session_row.project_id, write=False)
        except Exception as exc:  # noqa: BLE001
            raise DispatcherError(getattr(exc, "message", str(exc)), code="FORBIDDEN", status_code=403) from exc

        conv = await conv_service.get_conversation_by_session(db, session_row.session_id)
        if idempotency_key:
            existing_key = (
                await db.execute(
                    select(IdempotencyKey).where(
                        IdempotencyKey.scope == "message.create", IdempotencyKey.key == idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if existing_key is not None:
                ref_id = (existing_key.response_ref or {}).get("id")
                existing_msg = await db.get(Message, conv_service._uuid(ref_id)) if ref_id else None
                if existing_msg is not None and (existing_msg.payload or {}).get("_processed"):
                    replay_payload = conv_service.message_to_dict(existing_msg)
                    assistant_reply = await _find_assistant_reply(db, conv.id, existing_msg.sequence)
                    return {"message": replay_payload, "replayed": True, "assistant_message": assistant_reply, "intent": None, "dispatch": None}
        user_msg, replayed = await conv_service.append_message(
            db,
            session=session_row,
            conversation=conv,
            role="user",
            content=content,
            message_type=MessageType.TEXT.value,
            payload={"schema_version": "v1"},
            operation_id=operation_id,
            created_by=principal.user_id,
            idempotency_key=idempotency_key,
            return_replayed=True,
        )
        # 若命中已完成的幂等键，直接返回首次消息及对应 assistant 回复（若仍在处理中则回复稍后由 SSE 推送），不重复触发写操作
        if replayed:
            assistant_reply = await _find_assistant_reply(db, conv.id, int(user_msg.get("sequence") or 0))
            return {"message": user_msg, "replayed": True, "assistant_message": assistant_reply, "intent": None, "dispatch": None}

        ctx = await self._context_builder.build(db, session_row)
        user_prompt_context = {
            **ctx,
            "user_message": content,
            "task_context": dict(task_context or {}),
            "response_language": (self._intent_agent.get("context_config") or {}).get("response_language", "zh-CN"),
        }
        intent_assembled = self._assembler.assemble(
            task_role="conversation_intent",
            agent_config=self._intent_agent,
            effective_tools=[],
            dynamic_context=user_prompt_context,
            token_budget=2000,
        )
        classification_failure: str | None = None
        intent_result = None
        # 释放数据库事务后再调用模型，避免慢 LLM 调用持有连接/行锁
        await db.commit()
        try:
            raw = await _maybe_await(
                self._llm_call(
                    messages=intent_assembled.messages,
                    tools=[],
                    task_role="conversation_intent",
                    agent=self._intent_agent,
                    context=ctx,
                )
            )
            if isinstance(raw, dict):
                raw = raw.get("structured_output") or raw.get("content") or raw
            intent_result = parse_intent_response(raw)
            if intent_result.confidence < self._threshold:
                classification_failure = f"LOW_CONFIDENCE:{intent_result.confidence:.2f}"
        except IntentParseError as exc:
            classification_failure = f"SCHEMA_ERROR:{exc}"
        except Exception as exc:  # noqa: BLE001 - 超时/识别失败降级
            classification_failure = f"INTENT_ERROR:{type(exc).__name__}"

        dispatch_result: dict[str, Any]
        if classification_failure or intent_result is None:
            # 低置信度/Schema 失败/超时：不写、不建 Run，返回澄清
            await write_audit(
                db,
                actor=principal.user_id,
                action="conversation.intent_classification_failed",
                target_type="message",
                target_id=user_msg["id"],
                project_id=session_row.project_id,
                session_id=session_row.session_id,
                result="rejected",
                reason=classification_failure,
                context={"message": content[:200]},
            )
            dispatch_result = {
                "intent": None,
                "status": "clarification",
                "executed": False,
                "operation_id": None,
                "run_id": None,
                "data": {"classification_failure": classification_failure},
            }
        else:
            try:
                dispatch_result = await self._dispatcher.dispatch(
                    db,
                    principal=principal,
                    session_row=session_row,
                    conversation_row=conv,
                    intent=intent_result.intent,
                    params=intent_result.params,
                    confidence=intent_result.confidence,
                    user_message_id=user_msg["id"],
                    idempotency_key=idempotency_key,
                    reply_content=content,
                )
            except Exception as exc:  # noqa: BLE001 - 领域拒绝（RunError/工具预算等）转为受控拒绝结果并回滚部分写入
                if not (isinstance(exc, DispatcherError) or getattr(exc, "status_code", None)):
                    raise
                sid_val = session_row.session_id
                proj_val = session_row.project_id
                await db.rollback()
                session_row = await session_service.get_session_row(db, sid_val)
                conv = await conv_service.get_conversation_by_session(db, sid_val)
                code = getattr(exc, "code", None) or "DISPATCH_REJECTED"
                message_text = str(exc)
                await write_audit(
                    db,
                    actor=principal.user_id,
                    action="conversation.dispatch_rejected",
                    target_type="message",
                    target_id=user_msg["id"],
                    project_id=proj_val,
                    session_id=sid_val,
                    result="rejected",
                    reason=f"{code}:{message_text}",
                )
                dispatch_result = {
                    "intent": intent_result.intent,
                    "status": "rejected",
                    "executed": False,
                    "operation_id": None,
                    "run_id": None,
                    "error": {"code": code, "message": message_text},
                    "data": {},
                }

        # 第二步：conversation_reply 生成回复（基于后端执行结果与上下文摘要）
        reply_context = {
            **ctx,
            "intent": intent_result.to_dict() if intent_result else None,
            "classification_failure": classification_failure,
            "dispatch_result": dispatch_result,
        }
        reply_assembled = self._assembler.assemble(
            task_role="conversation_reply",
            agent_config=self._reply_agent,
            effective_tools=[],
            dynamic_context=reply_context,
            token_budget=3000,
        )
        reply_text = ""
        # 释放 dispatch 写入事务后再调用回复模型；后续写入使用新事务
        await db.commit()
        try:
            raw_reply = await _maybe_await(
                self._llm_call(
                    messages=reply_assembled.messages,
                    tools=[],
                    task_role="conversation_reply",
                    agent=self._reply_agent,
                    context=reply_context,
                )
            )
            if isinstance(raw_reply, dict):
                raw_reply = raw_reply.get("content") or raw_reply.get("structured_output") or ""
            reply_text = str(raw_reply or "").strip()
        except Exception:  # noqa: BLE001 - 回复生成失败使用确定性降级
            reply_text = ""
        if not reply_text:
            if dispatch_result.get("status") == "clarification":
                reply_text = "我还不确定您的意图，请补充说明您希望我做什么（提问、补充信息、更新产物、生成 Plan 或完成 Session）。"
            elif dispatch_result.get("status") == "rejected":
                err = dispatch_result.get("error") or {}
                reply_text = f"操作被拒绝：{err.get('message') or err.get('code') or '未授权'}"
            elif dispatch_result.get("status") == "executed":
                reply_text = f"操作已执行，操作标识：{dispatch_result.get('operation_id')}"
            else:
                reply_text = "已收到。"

        card_payload = {
            "schema_version": "v1",
            "action": dispatch_result.get("intent") or dispatch_result.get("status"),
            "intent": dispatch_result.get("intent"),
            "status": dispatch_result.get("status"),
            "operation_id": dispatch_result.get("operation_id"),
            "run_id": dispatch_result.get("run_id"),
            "data": dispatch_result.get("data") or {},
            "error": dispatch_result.get("error"),
            "classification_failure": classification_failure,
            "_processed": True,
        }
        msg_type = MessageType.ACTION_REQUEST.value if dispatch_result.get("status") == "action_required" else (
            MessageType.KNOWLEDGE_SUGGESTION.value if dispatch_result.get("intent") == Intent.KNOWLEDGE_NOMINATION.value and dispatch_result.get("executed") else MessageType.TEXT.value
        )
        assistant_msg = await conv_service.append_message(
            db,
            session=session_row,
            conversation=conv,
            role="assistant",
            content=reply_text,
            message_type=msg_type,
            payload=card_payload,
            operation_id=dispatch_result.get("operation_id"),
            run_id=dispatch_result.get("run_id"),
            artifact_refs=dispatch_result.get("artifact_refs") or [],
            created_by=f"assistant:{principal.user_id}",
        )
        # 标记用户消息已处理（供幂等重放判断）
        user_row = await db.get(Message, conv_service._uuid(user_msg["id"]))
        if user_row is not None:
            user_row.payload = {**(user_row.payload or {}), "_processed": True}
            await db.flush()
        return {
            "message": user_msg,
            "assistant_message": assistant_msg,
            "intent": intent_result.to_dict() if intent_result else None,
            "dispatch": dispatch_result,
            "classification_failure": classification_failure,
            "replayed": False,
        }
