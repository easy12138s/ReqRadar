"""Intent/Action Dispatcher：Schema/业务/权限/幂等校验与白名单 Action 执行。"""

from __future__ import annotations

import inspect
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.artifacts import service as artifact_service
from reqradar.cognitive_rt.domain import conversation as conv_service
from reqradar.cognitive_rt.domain import run as run_service
from reqradar.cognitive_rt.domain.audit import write_audit
from reqradar.cognitive_rt.domain.enums import (
    AnalysisSessionStatus as SS,
    ArtifactType,
    Intent,
    RunStatus,
)
from reqradar.cognitive_rt.domain.models import Artifact, Run
from reqradar.cognitive_rt.domain.principal import Principal, PrincipalError
from reqradar.cognitive_rt.domain.session import ensure_session_writable
from reqradar.cognitive_rt.domain.state_machines import StateTransitionError
from reqradar.kernel.models import CognitiveSession

WRITE_INTENTS = frozenset(
    {
        Intent.USER_SUPPLEMENT.value,
        Intent.ARTIFACT_EDIT.value,
        Intent.INCREMENTAL_EXPLORATION.value,
        Intent.LOCAL_VALIDATION.value,
        Intent.PLAN_GENERATION.value,
        Intent.KNOWLEDGE_NOMINATION.value,
        Intent.FINALIZE_SESSION.value,
    }
)

RUN_CREATING_INTENTS = {
    Intent.INCREMENTAL_EXPLORATION.value: "INCREMENTAL_EXPLORATION",
    Intent.LOCAL_VALIDATION.value: "LOCAL_VALIDATION",
    Intent.PLAN_GENERATION.value: "PLAN_GENERATION",
}

ACTION_WHITELIST = frozenset(i.value for i in Intent)


class DispatcherError(Exception):
    def __init__(self, message: str, *, code: str = "DISPATCH_REJECTED", status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


class ActionDispatcher:
    """LLM 输出只作为候选意图；所有参数在此重新校验后才调用领域服务。"""

    def __init__(
        self,
        *,
        nomination_creator: Callable[..., Any] | None = None,
        finalize_trigger: Callable[..., Any] | None = None,
        project_wiki_search: Callable[..., Any] | None = None,
        default_confidence_threshold: float = 0.7,
    ) -> None:
        self._nomination_creator = nomination_creator
        self._finalize_trigger = finalize_trigger
        self._project_wiki_search = project_wiki_search
        self.default_confidence_threshold = default_confidence_threshold

    async def _create_frozen_run(
        self,
        db: AsyncSession,
        *,
        session_row: CognitiveSession,
        run_type: str,
        conversation_id: Any,
        user_message_id: Any,
        idempotency_key: str | None,
        actor: str,
    ) -> dict[str, Any]:
        """对话触发的 Run 同样冻结多角色快照并生成 RunInputSnapshot；外部 HTTP 预取在写事务前完成。"""
        from reqradar.cognitive_rt.harness import input_snapshot as input_snapshot_service
        from reqradar.llm import roles as llm_roles

        input_cfg = dict((session_row.config or {}).get("input_snapshot") or {})
        frozen = await llm_roles.build_run_snapshot(db, run_type=run_type, input_snapshot=input_cfg)
        cognition_version = (
            await input_snapshot_service.fetch_cognition_version(session_row.project_id)
            if session_row.project_id else 0
        )
        pw_items: list[Any] = []
        if self._project_wiki_search is not None and session_row.project_id:
            res = await _maybe_await(self._project_wiki_search(project_id=str(session_row.project_id)))
            if isinstance(res, dict):
                pw_items = list(res.get("items") or res.get("entries") or [])
            elif isinstance(res, list):
                pw_items = list(res)
        run = await run_service.create_run(
            db,
            session_id=session_row.session_id,
            run_type=run_type,
            conversation_id=conversation_id,
            triggered_by_message_id=user_message_id,
            profile_snapshot=frozen,
            budget=frozen.get("budget"),
            idempotency_key=idempotency_key,
            actor=actor,
        )
        snap = await input_snapshot_service.build_run_input_snapshot(
            db, run_id=run["id"], session_row=session_row,
            cognition_version=cognition_version,
            project_wiki_search=lambda **kw: {"items": pw_items},
        )
        run["input_snapshot_id"] = snap["id"]
        return run

    async def dispatch(
        self,
        db: AsyncSession,
        *,
        principal: Principal,
        session_row: CognitiveSession,
        conversation_row,
        intent: str,
        params: dict[str, Any],
        confidence: float,
        user_message_id: Any | None = None,
        idempotency_key: str | None = None,
        reply_content: str = "",
    ) -> dict[str, Any]:
        if intent not in ACTION_WHITELIST:
            await self._audit(db, principal, session_row, "dispatch.validate", result="rejected", reason=f"未知意图 {intent}")
            raise DispatcherError(f"未知意图: {intent}", code="UNKNOWN_INTENT", status_code=422)

        # 只读问答：任何状态均可（但 FINALIZING/COMPLETED 已关闭对话写入；由 runtime 入口拦截消息写入）
        if intent == Intent.READ_ONLY_QUERY.value:
            return {
                "intent": intent,
                "status": "read_only_answer",
                "executed": False,
                "operation_id": None,
                "run_id": None,
                "data": {"question": str(params.get("question") or reply_content or "")},
            }

        # 生命周期只读强制
        try:
            ensure_session_writable(session_row, action=f"执行写意图 {intent}")
        except StateTransitionError as exc:
            await self._audit(db, principal, session_row, "dispatch.readonly", result="rejected", reason=intent)
            raise DispatcherError(str(exc), code=getattr(exc, "code", "SESSION_READ_ONLY"), status_code=403) from exc

        # 权限强制（LLM 无授权能力）
        try:
            principal.ensure_project(session_row.project_id, write=True)
        except PrincipalError as exc:
            await self._audit(db, principal, session_row, "dispatch.permission", result="rejected", reason=f"{intent}:{exc.code}")
            raise DispatcherError(exc.message, code="FORBIDDEN", status_code=403) from exc

        handler = getattr(self, f"_handle_{intent.lower()}")
        result = await handler(
            db,
            principal=principal,
            session_row=session_row,
            conversation_row=conversation_row,
            params=params,
            user_message_id=user_message_id,
            idempotency_key=idempotency_key,
            reply_content=reply_content,
        )
        await self._audit(db, principal, session_row, f"dispatch.{intent.lower()}", result="success", reason=result.get("operation_id"))
        return result

    async def _audit(self, db, principal, session_row, action, *, result, reason=None):
        await write_audit(
            db,
            actor=principal.user_id,
            action=action,
            target_type="conversation_action",
            target_id=str(session_row.session_id),
            project_id=session_row.project_id,
            session_id=session_row.session_id,
            result=result,
            reason=reason,
        )

    async def _handle_user_supplement(
        self, db, *, principal, session_row, conversation_row, params, user_message_id,
        idempotency_key, reply_content,
    ) -> dict[str, Any]:
        content = str(params.get("content") or reply_content or "").strip()
        if not content:
            raise DispatcherError("USER_SUPPLEMENT 缺少 content", code="VALIDATION_ERROR", status_code=422)
        # WAITING_USER Run 恢复
        waiting = (
            await db.execute(
                select(Run).where(
                    Run.session_id == session_row.session_id,
                    Run.status == RunStatus.WAITING_USER.value,
                )
            )
        ).scalar_one_or_none()
        run_id = str(waiting.id) if waiting else None
        await run_service.resume_with_session_input(db, waiting.id, content=content, created_by=principal.user_id) if waiting else None
        saved = await conv_service.save_session_input(
            db,
            session=session_row,
            content=content,
            input_type="supplement",
            message_id=user_message_id,
            run_id=waiting.id if waiting else None,
            created_by=principal.user_id,
            idempotency_key=idempotency_key,
        )
        return {
            "intent": Intent.USER_SUPPLEMENT.value,
            "status": "executed",
            "executed": True,
            "operation_id": f"input:{saved['id']}",
            "run_id": run_id,
            "data": {"session_input": saved},
        }

    async def _handle_incremental_exploration(self, db, *, principal, session_row, conversation_row, params, user_message_id, idempotency_key, reply_content):
        content = str(params.get("focus") or params.get("query") or reply_content or "").strip()
        saved = await conv_service.save_session_input(
            db, session=session_row, content=content, input_type="exploration_focus",
            message_id=user_message_id, created_by=principal.user_id,
        )
        run = await self._create_frozen_run(
            db, session_row=session_row, run_type="INCREMENTAL_EXPLORATION",
            conversation_id=conversation_row.id if conversation_row else None,
            user_message_id=user_message_id,
            idempotency_key=idempotency_key, actor=principal.user_id,
        )
        return self._run_result(Intent.INCREMENTAL_EXPLORATION.value, run, saved)

    async def _handle_local_validation(self, db, *, principal, session_row, conversation_row, params, user_message_id, idempotency_key, reply_content):
        content = str(params.get("scope") or params.get("query") or reply_content or "").strip()
        saved = await conv_service.save_session_input(
            db, session=session_row, content=content, input_type="validation_scope",
            message_id=user_message_id, created_by=principal.user_id,
        )
        run = await self._create_frozen_run(
            db, session_row=session_row, run_type="LOCAL_VALIDATION",
            conversation_id=conversation_row.id if conversation_row else None,
            user_message_id=user_message_id,
            idempotency_key=idempotency_key, actor=principal.user_id,
        )
        return self._run_result(Intent.LOCAL_VALIDATION.value, run, saved)

    async def _handle_plan_generation(self, db, *, principal, session_row, conversation_row, params, user_message_id, idempotency_key, reply_content):
        content = str(params.get("goal") or params.get("query") or reply_content or "").strip()
        saved = await conv_service.save_session_input(
            db, session=session_row, content=content, input_type="plan_goal",
            message_id=user_message_id, created_by=principal.user_id,
        )
        run = await self._create_frozen_run(
            db, session_row=session_row, run_type="PLAN_GENERATION",
            conversation_id=conversation_row.id if conversation_row else None,
            user_message_id=user_message_id,
            idempotency_key=idempotency_key, actor=principal.user_id,
        )
        return self._run_result(Intent.PLAN_GENERATION.value, run, saved)

    @staticmethod
    def _run_result(intent: str, run: dict[str, Any], saved: dict[str, Any]) -> dict[str, Any]:
        return {
            "intent": intent,
            "status": "executed",
            "executed": True,
            "operation_id": f"run:{run['id']}",
            "run_id": run["id"],
            "data": {"run": run, "session_input": saved},
        }

    async def _handle_artifact_edit(self, db, *, principal, session_row, conversation_row, params, user_message_id, idempotency_key, reply_content):
        artifact_id = params.get("artifact_id")
        new_content = params.get("new_content") or params.get("content")
        expected = params.get("expected_parent_revision_id")
        if not artifact_id or new_content is None or expected is None:
            raise DispatcherError("ARTIFACT_EDIT 需要 artifact_id/new_content/expected_parent_revision_id", code="VALIDATION_ERROR", status_code=422)
        artifact = await db.get(Artifact, artifact_service._uuid(artifact_id))
        if artifact is None or artifact.session_id != session_row.session_id:
            raise DispatcherError("Artifact 不属于当前 Session", code="ARTIFACT_NOT_FOUND", status_code=404)
        if not params.get("confirmed"):
            return {
                "intent": Intent.ARTIFACT_EDIT.value,
                "status": "action_required",
                "executed": False,
                "operation_id": None,
                "run_id": None,
                "data": {
                    "card_type": "ACTION_REQUEST",
                    "action": "ARTIFACT_EDIT",
                    "artifact_id": str(artifact.id),
                    "expected_parent_revision_id": str(expected),
                    "requires_confirmation": True,
                },
            }
        rev = await artifact_service.create_revision(
            db,
            artifact_id=artifact.id,
            content=str(new_content),
            session_row=session_row,
            expected_parent_revision_id=expected,
            source_type="user_edit",
            created_by=principal.user_id,
            idempotency_key=idempotency_key,
        )
        return {
            "intent": Intent.ARTIFACT_EDIT.value,
            "status": "executed",
            "executed": True,
            "operation_id": f"revision:{rev['id']}",
            "run_id": None,
            "data": {"revision": rev},
            "artifact_refs": [artifact.id, rev["id"]],
        }

    async def _handle_knowledge_nomination(self, db, *, principal, session_row, conversation_row, params, user_message_id, idempotency_key, reply_content):
        title = str(params.get("title") or "").strip()
        content = str(params.get("content") or "").strip()
        if not title or not content:
            raise DispatcherError("KNOWLEDGE_NOMINATION 需要 title 与 content", code="VALIDATION_ERROR", status_code=422)
        if self._nomination_creator is None:
            return {
                "intent": Intent.KNOWLEDGE_NOMINATION.value,
                "status": "action_required",
                "executed": False,
                "operation_id": None,
                "run_id": None,
                "data": {"card_type": "ACTION_REQUEST", "action": "KNOWLEDGE_NOMINATION", "title": title},
            }
        result = await _maybe_await(
            self._nomination_creator(
                session=session_row, principal=principal, title=title, content=content,
                knowledge_type=str(params.get("knowledge_type") or "constraint"),
                source_type="USER", idempotency_key=idempotency_key,
            )
        )
        return {
            "intent": Intent.KNOWLEDGE_NOMINATION.value,
            "status": "executed",
            "executed": True,
            "operation_id": f"nomination:{result.get('id')}",
            "run_id": None,
            "data": result,
        }

    async def _handle_finalize_session(self, db, *, principal, session_row, conversation_row, params, user_message_id, idempotency_key, reply_content):
        if self._finalize_trigger is None:
            return {
                "intent": Intent.FINALIZE_SESSION.value,
                "status": "action_required",
                "executed": False,
                "operation_id": None,
                "run_id": None,
                "data": {"card_type": "ACTION_REQUEST", "action": "FINALIZE_SESSION"},
            }
        result = await _maybe_await(
            self._finalize_trigger(
                db=db, session_row=session_row, principal=principal, reason="conversation", idempotency_key=idempotency_key
            )
        )
        return {
            "intent": Intent.FINALIZE_SESSION.value,
            "status": "executed",
            "executed": True,
            "operation_id": result.get("operation_id"),
            "run_id": None,
            "data": result,
        }
