"""Session 生命周期服务 — 创建、启动、取消、查询 Session。"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from reqradar.cognitive_rt.runtime.checkpoint import CheckpointManager, StateSummary
from reqradar.cognitive_rt.runtime.checkpoint_storage import CheckpointStorage
from reqradar.cognitive_rt.runtime.events import EventPublisher
from reqradar.cognitive_rt.runtime.session import (
    IllegalTransitionError,
    SessionStateMachine,
    create_session,
)
from reqradar.cognitive_rt.runtime.wiki import (
    RuntimeWikiService,
    WikiError,
    WikiNotFoundError,
    WikiRevisionMismatchError,
)
from reqradar.kernel.enums import (
    CheckpointType,
    EventLevel,
    EventType,
    SessionStatus,
)

logger = logging.getLogger(__name__)

_TERMINAL_STATUSES = frozenset(
    {
        SessionStatus.COMPLETED,
        SessionStatus.FAILED,
        SessionStatus.CANCELLED,
        SessionStatus.TIMEOUT,
        SessionStatus.ABORTED,
    }
)

_TERMINAL_STATUS_VALUES = frozenset(status.value for status in _TERMINAL_STATUSES)

_SOURCE_CONTEXT_KIND = {
    "inference": "INFERRED_KNOWLEDGE",
    "memory_ref": "MEMORY",
    "code_evidence": "SOURCE_CODE",
    "git_history": "GIT_HISTORY",
}


def _safe_uuid(value: str | None) -> UUID | None:
    """将字符串安全转换为 UUID，非法值返回 None。"""
    if not value:
        return None
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _compute_query_vector(query: str) -> list[float] | None:
    """尝试为分析检索生成查询向量；未配置/失败时返回 None 降级关键词检索。"""
    from reqradar.cognitive_rt.cognition.project_documents import analysis_query_embedding_enabled

    if not str(query or "").strip() or not analysis_query_embedding_enabled():
        return None
    fn = None
    try:
        from reqradar.kernel.embedding import ReqRadarEmbeddingFunction

        fn = ReqRadarEmbeddingFunction(timeout=5)
        vectors = fn([str(query)[:2000]])
        if vectors and vectors[0]:
            return [float(x) for x in vectors[0]]
    except Exception as e:
        logger.debug("分析查询向量生成失败，降级关键词检索: %s", e)
    finally:
        if fn is not None:
            fn.close()
    return None


class CheckpointNotFoundError(LookupError):
    """指定会话或版本的检查点不存在。"""


@dataclass
class SessionInfo:
    """Session 信息摘要。"""

    session_id: str
    project_id: str
    user_id: str
    status: SessionStatus
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    total_reasoning_steps: int = 0
    total_tool_calls: int = 0
    last_checkpoint_version: int = 0
    requirement_text: str = ""
    config: dict = field(default_factory=dict)
    error_message: str | None = None
    report_data: dict | None = None


class SessionService:
    """Session 生命周期服务。"""

    def __init__(
        self,
        event_publisher: EventPublisher | None = None,
        checkpoint_manager: CheckpointManager | None = None,
        checkpoint_storage: CheckpointStorage | None = None,
        db_session_factory: object | None = None,
        sync_db_session_factory: object | None = None,
    ) -> None:
        """初始化服务。

        Args:
            event_publisher: 事件发布器
            checkpoint_manager: Checkpoint 管理器
            checkpoint_storage: Checkpoint 存储
            db_session_factory: 可选的异步数据库会话工厂（PG 持久化）
            sync_db_session_factory: 可选的同步数据库会话工厂（同步 PG 查询/状态更新）
        """
        self._publisher = event_publisher or EventPublisher()
        self._checkpoint_mgr = checkpoint_manager or CheckpointManager()
        self._checkpoint_storage = checkpoint_storage or CheckpointStorage()
        self._db_session_factory = db_session_factory
        self._sync_db_session_factory = sync_db_session_factory
        self._llm_client: object | None = None
        self._knowledge_client: object | None = None
        self._wiki_service = RuntimeWikiService(db_session_factory)
        self._sessions: dict[str, SessionStateMachine] = {}
        self._active_agents: dict[str, object] = {}
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._background_tasks: set[asyncio.Task] = set()

    def set_db_session_factory(self, factory: object) -> None:
        """设置异步数据库会话工厂。"""
        self._db_session_factory = factory
        self._wiki_service.set_db_session_factory(factory)

    def set_wiki_service(self, service: RuntimeWikiService) -> None:
        """注入 Runtime Wiki 服务（测试/自定义存储）。"""
        self._wiki_service = service

    def get_wiki_service(self) -> RuntimeWikiService:
        return self._wiki_service

    def set_llm_client(self, llm_client: object) -> None:
        """设置 LLM 客户端引用（用于 create 阶段预检 LLM 是否配置）。"""
        self._llm_client = llm_client

    def set_knowledge_client(self, client: object | None) -> None:
        """设置 knowledge-service 客户端引用（供分析沉淀与上下文召回使用）。"""
        self._knowledge_client = client

    def set_sync_db_session_factory(self, factory: object) -> None:
        """设置同步数据库会话工厂（用于线程池中执行的同步 PG 查询）。"""
        self._sync_db_session_factory = factory

    def _session_lock(self, session_id: str) -> asyncio.Lock:
        """获取 Session 级完成/取消互斥锁（单进程内串行化）。"""
        lock = self._session_locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            self._session_locks[session_id] = lock
        return lock

    async def create(
        self,
        project_id: str,
        user_id: str,
        config: dict | None = None,
        requirement_text: str = "",
    ) -> SessionInfo:
        """创建新 Session。

        先将 Session 写入 PG，再发布事件，避免事件持久化时外键约束失败。

        Args:
            project_id: 项目 ID
            user_id: 用户 ID
            config: 会话配置
            requirement_text: 需求文本，写入 config["requirement_text"]

        Returns:
            Session 信息

        Raises:
            LLMError: LLM 未配置，拒绝创建分析任务
        """
        # LLM 预检：未配置 LLM 时直接拒绝创建，避免产生无法启动的垃圾 Session
        from reqradar.cognitive_rt.cognition.llm_client import LLMError

        if self._llm_client is not None:
            api_key = getattr(self._llm_client, "_api_key", "")
            if not api_key:
                raise LLMError(
                    "LLM_API_KEY 未配置，无法创建分析任务。请在设置页面配置 LLM 后重试。"
                )

        session_config = dict(config or {})
        if requirement_text:
            session_config["requirement_text"] = requirement_text
        else:
            session_config.setdefault("requirement_text", "")

        session_id = str(uuid4())
        sm = create_session(session_id, project_id, user_id, session_config)

        # 自动转换到 READY
        with contextlib.suppress(IllegalTransitionError):
            sm.transition(SessionStatus.READY)

        self._sessions[session_id] = sm

        # 先持久化 Session 到 PG，确保事件持久化时外键约束不失败
        if self._db_session_factory:
            await self._persist_session_to_pg(
                session_id, project_id, user_id, sm.status, session_config
            )
            try:
                await self._wiki_service.ensure_wiki(session_id, project_id)
            except Exception as e:
                logger.debug("Runtime Wiki 初始化跳过: session=%s error=%s", session_id, e)

        # Session 写入 PG 后再发布事件
        self._publisher.publish(
            session_id=session_id,
            event_type=EventType.SESSION_CREATED,
            event_level=EventLevel.SESSION,
            producer="session_service",
            payload={"project_id": project_id, "user_id": user_id},
        )

        logger.info("Session 创建: %s", session_id)

        return self._to_info(sm)

    async def start(
        self,
        session_id: str,
        agent: object | None = None,
        llm_client: object | None = None,
        tool_registry: object | None = None,
        config: object = None,
        section_descriptions: object = None,
        project_memory: object = None,
        requirement_text: str | None = None,
        resume_from: int | None = None,
    ) -> SessionInfo:
        """启动 Session。

        Args:
            session_id: Session ID
            agent: Runner Agent 实例
            llm_client: LLM 客户端
            tool_registry: 工具注册表
            config: 运行配置
            section_descriptions: 章节描述
            project_memory: 项目记忆
            requirement_text: 需求文本
            resume_from: 从指定步骤恢复

        Returns:
            Session 信息

        Raises:
            KeyError: Session 不存在
            IllegalTransitionError: 非法转换
            LLMError: LLM 未配置（当需要启动分析时）
        """
        # LLM 可用性预检：若需启动分析但 LLM 未配置，直接拒绝，避免进入死循环
        if agent is not None and llm_client is not None and tool_registry is not None:
            from reqradar.cognitive_rt.cognition.llm_client import LLMError

            api_key = getattr(llm_client, "_api_key", "")
            if not api_key:
                raise LLMError("LLM_API_KEY 未配置，无法启动分析。请在设置页面配置 LLM 后重试。")

        sm = await self._get(session_id)

        saved_config = dict(sm.state.config or {})
        override_config = dict(config) if isinstance(config, dict) else {}
        merged_config = {**saved_config, **override_config}
        if requirement_text is not None:
            merged_config["requirement_text"] = requirement_text
        sm.state.config = merged_config
        effective_requirement = str(merged_config.get("requirement_text", "") or "")

        sm.transition(SessionStatus.RUNNING)

        self._publisher.publish(
            session_id=session_id,
            event_type=EventType.SESSION_STARTED,
            event_level=EventLevel.SESSION,
            producer="session_service",
        )

        logger.info("Session 启动: %s", session_id)

        # 如果提供了 Runner 参数，异步启动分析
        if agent is not None and llm_client is not None and tool_registry is not None:
            self._active_agents[session_id] = agent
            task = asyncio.create_task(
                self._run_analysis(
                    session_id=session_id,
                    agent=agent,
                    llm_client=llm_client,
                    tool_registry=tool_registry,
                    config=merged_config,
                    section_descriptions=section_descriptions,
                    project_memory=project_memory,
                    requirement_text=effective_requirement,
                    resume_from=resume_from,
                )
            )
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)

        return self._to_info(sm)

    async def cancel(self, session_id: str) -> SessionInfo:
        """取消 Session。

        Args:
            session_id: Session ID

        Returns:
            Session 信息
        """
        active_agent = self._active_agents.get(session_id)
        if active_agent is not None and hasattr(active_agent, "cancel"):
            try:
                active_agent.cancel()
            except Exception as e:
                logger.warning("取消 Agent 失败: session=%s, error=%s", session_id, e)

        async with self._session_lock(session_id):
            return await self._cancel_locked(session_id)

    async def _cancel_locked(self, session_id: str) -> SessionInfo:
        """在 Session 锁内完成取消状态转换与持久化。"""
        sm = await self._get(session_id)
        current = sm.status

        if current == SessionStatus.RUNNING:
            sm.transition(SessionStatus.CANCELLING)
            sm.transition(SessionStatus.CANCELLED)
        elif current == SessionStatus.READY:
            sm.transition(SessionStatus.CANCELLED)
        elif current == SessionStatus.WAITING_INPUT:
            sm.transition(SessionStatus.CANCELLING)
            sm.transition(SessionStatus.CANCELLED)
        else:
            raise IllegalTransitionError(current, SessionStatus.CANCELLED)

        self._publisher.publish(
            session_id=session_id,
            event_type=EventType.SESSION_CANCELLED,
            event_level=EventLevel.SESSION,
            producer="session_service",
        )

        logger.info("Session 取消: %s", session_id)

        # 更新 PG 状态（在线程池中执行同步 DB 操作，避免阻塞事件循环）
        await asyncio.to_thread(
            self._update_pg_status_sync, session_id, SessionStatus.CANCELLED, sm.state
        )

        await self._cleanup_terminal_session(
            session_id, keep_sequences=session_id in self._active_agents
        )
        return self._to_info(sm)

    async def complete(self, session_id: str, persist: bool = True) -> SessionInfo:
        """完成 Session。

        Args:
            session_id: Session ID
            persist: 是否写入 PG 终态；统一完成事务已写入时传 False

        Returns:
            Session 信息
        """
        sm = await self._get(session_id)
        if sm.status == SessionStatus.COMPLETED:
            return self._to_info(sm)

        sm.transition(SessionStatus.COMPLETED)

        self._publisher.publish(
            session_id=session_id,
            event_type=EventType.SESSION_COMPLETED,
            event_level=EventLevel.SESSION,
            producer="session_service",
        )

        logger.info("Session 完成: %s", session_id)

        if persist:
            # 更新 PG 状态（在线程池中执行同步 DB 操作，避免阻塞事件循环）
            await asyncio.to_thread(
                self._update_pg_status_sync,
                session_id,
                SessionStatus.COMPLETED,
                sm.state,
            )

        await self._cleanup_terminal_session(
            session_id, keep_sequences=session_id in self._active_agents
        )
        return self._to_info(sm)

    async def fail(
        self, session_id: str, error_message: str, error_type: str = "unknown"
    ) -> SessionInfo:
        """标记 Session 失败。

        Args:
            session_id: Session ID
            error_message: 错误信息
            error_type: 错误类型

        Returns:
            Session 信息
        """
        sm = await self._get(session_id)
        if sm.status == SessionStatus.FAILED:
            return self._to_info(sm)
        if sm.status in (
            SessionStatus.COMPLETED,
            SessionStatus.CANCELLED,
            SessionStatus.TIMEOUT,
            SessionStatus.ABORTED,
        ):
            logger.warning("Session 已处于终态 %s，跳过 fail 转换: %s", sm.status.value, session_id)
            return self._to_info(sm)
        sm.transition(SessionStatus.FAILED, error_message=error_message, error_type=error_type)

        self._publisher.publish(
            session_id=session_id,
            event_type=EventType.SESSION_FAILED,
            event_level=EventLevel.SESSION,
            producer="session_service",
            payload={"error_message": error_message, "error_type": error_type},
        )

        logger.info("Session 失败: %s, error=%s", session_id, error_message)

        # 更新 PG 状态（在线程池中执行同步 DB 操作，避免阻塞事件循环）
        await asyncio.to_thread(
            self._update_pg_status_sync, session_id, SessionStatus.FAILED, sm.state
        )

        await self._cleanup_terminal_session(
            session_id, keep_sequences=session_id in self._active_agents
        )
        return self._to_info(sm)

    async def _cleanup_terminal_session(
        self, session_id: str, *, keep_sequences: bool = False
    ) -> None:
        """终态 Session 落库后清理内存事件与状态机缓存；持久化失败时保留事件。"""
        drained_ok = True
        try:
            await self._publisher.drain(session_id)
        except Exception as e:
            drained_ok = False
            logger.warning("终态事件持久化失败: session=%s error=%s", session_id, e)
        if drained_ok:
            self._publisher.clear(session_id, clear_sequences=not keep_sequences)
        self._sessions.pop(session_id, None)

    async def checkpoint(
        self,
        session_id: str,
        checkpoint_type: CheckpointType = CheckpointType.STEP_COMPLETE,
        current_step: int = 0,
        evidence_count: int = 0,
        dimension_status: dict | None = None,
    ) -> str:
        """创建 Checkpoint。

        Args:
            session_id: Session ID
            checkpoint_type: Checkpoint 类型
            current_step: 当前步骤
            evidence_count: 证据数
            dimension_status: 维度状态

        Returns:
            Checkpoint ID
        """
        sm = await self._get(session_id)

        # 转换到 CHECKPOINTING
        if sm.status == SessionStatus.RUNNING:
            sm.transition(SessionStatus.CHECKPOINTING)

        summary = StateSummary(
            current_step=current_step,
            evidence_count=evidence_count,
            dimension_status=dimension_status or {},
        )

        hot_state: dict = {}
        active_agent = self._active_agents.get(session_id)
        if active_agent is not None and hasattr(active_agent, "get_context_snapshot"):
            try:
                hot_state = {"agent_snapshot": active_agent.get_context_snapshot()}
            except Exception as e:
                logger.warning("收集 Agent 快照失败: session=%s error=%s", session_id, e)
        wiki_revision = 0
        try:
            wiki = await self._wiki_service.get_wiki(
                session_id, project_id=sm.state.project_id, include_entries=False
            )
            wiki_revision = int(wiki.get("revision", 0))
        except Exception as e:
            logger.debug("读取 Runtime Wiki revision 跳过: session=%s error=%s", session_id, e)
        record = self._checkpoint_mgr.create_checkpoint(
            session_id=session_id,
            checkpoint_type=checkpoint_type,
            state_summary=summary,
            hot_state=hot_state,
            wiki_revision=wiki_revision,
        )
        # create_checkpoint 内部已通过 self._storage.save() 持久化
        # 此处不再重复调用 save() 以避免双写导致 PG UNIQUE 冲突
        # 手动创建检查点必须等待 PG 落库完成后才能返回，避免立即查询/恢复 404
        try:
            await self._checkpoint_storage.drain(session_id)
        except Exception:
            if sm.status == SessionStatus.CHECKPOINTING:
                sm.transition(SessionStatus.RUNNING)
            raise

        # 更新 session 的 checkpoint version
        sm.state.last_checkpoint_version = record.version

        # 转换回 RUNNING
        if sm.status == SessionStatus.CHECKPOINTING:
            sm.transition(SessionStatus.RUNNING)

        self._publisher.publish(
            session_id=session_id,
            event_type=EventType.SESSION_CHECKPOINTED,
            event_level=EventLevel.SESSION,
            producer="session_service",
            payload={"version": record.version, "checkpoint_id": record.checkpoint_id},
        )

        return record.checkpoint_id

    async def get(self, session_id: str) -> SessionInfo:
        """获取 Session 信息。"""
        return self._to_info(await self._get(session_id))

    async def list_sessions(
        self,
        project_id: str | None = None,
        status: SessionStatus | None = None,
        limit: int = 50,
        project_ids: list[str] | None = None,
    ) -> list[SessionInfo]:
        """列出 Session — PG 历史为主，内存活跃状态覆盖同 ID 记录。"""
        merged: dict[str, SessionInfo] = {}
        allowed_projects = {str(p) for p in project_ids} if project_ids is not None else None

        if self._db_session_factory:
            try:
                for info in await self._list_pg_sessions(
                    project_id, status, limit, project_ids=project_ids
                ):
                    merged[info.session_id] = info
            except Exception as e:
                logger.warning("PG Session 列表查询失败: %s", e, exc_info=True)

        for sm in self._sessions.values():
            info = self._to_info(sm)
            if project_id is not None and info.project_id != project_id:
                continue
            if allowed_projects is not None and info.project_id not in allowed_projects:
                continue
            if status is not None and info.status != status:
                continue
            merged[info.session_id] = info

        result = sorted(
            merged.values(),
            key=lambda item: (
                item.created_at
                if item.created_at.tzinfo is not None
                else item.created_at.replace(tzinfo=UTC)
            ),
            reverse=True,
        )
        return result[:limit]

    async def _list_pg_sessions(
        self,
        project_id: str | None,
        status: SessionStatus | None,
        limit: int,
        *,
        project_ids: list[str] | None = None,
    ) -> list[SessionInfo]:
        """从 PG 查询历史 Session。"""
        from sqlalchemy import select

        from reqradar.kernel.models import CognitiveSession

        statement = select(CognitiveSession)
        if project_id is not None:
            project_uuid = _safe_uuid(project_id)
            if project_uuid is None:
                return []
            statement = statement.where(CognitiveSession.project_id == project_uuid)
        if project_ids is not None:
            allowed_uuids = [
                uuid_obj for pid in project_ids if (uuid_obj := _safe_uuid(pid)) is not None
            ]
            if not allowed_uuids:
                return []
            statement = statement.where(CognitiveSession.project_id.in_(allowed_uuids))
        if status is not None:
            statement = statement.where(CognitiveSession.status == status.value)
        statement = statement.order_by(CognitiveSession.created_at.desc()).limit(limit)

        async with self._db_session_factory() as db_session:
            rows = (await db_session.execute(statement)).scalars().all()
        return [self._row_to_info(row) for row in rows]

    def _row_to_info(self, row) -> SessionInfo:
        """将 CognitiveSession ORM 行转换为 SessionInfo。"""
        config = dict(getattr(row, "config", None) or {})
        state = dict(getattr(row, "state", None) or {})
        report_data = state.get("final_report_data")
        return SessionInfo(
            session_id=str(row.session_id),
            project_id=str(row.project_id) if row.project_id else "",
            user_id=str(row.user_id) if row.user_id else "",
            status=SessionStatus(row.status),
            created_at=row.created_at or datetime.now(UTC),
            started_at=getattr(row, "started_at", None),
            finished_at=getattr(row, "finished_at", None),
            total_reasoning_steps=getattr(row, "total_reasoning_steps", 0) or 0,
            total_tool_calls=getattr(row, "total_tool_calls", 0) or 0,
            last_checkpoint_version=getattr(row, "last_checkpoint_version", 0) or 0,
            requirement_text=str(config.get("requirement_text", "") or ""),
            config=config,
            error_message=getattr(row, "error_message", None),
            report_data=report_data if isinstance(report_data, dict) else None,
        )

    def get_events(self, session_id: str) -> list:
        """获取 Session 的事件列表（内存缓存）。"""
        return self._publisher.get_events(session_id)

    async def load_events_from_pg(
        self,
        session_id: str,
        event_type: str | None = None,
        level: str | None = None,
        since: int | None = None,
        limit: int = 100,
    ) -> list[dict]:
        """从 PG 读取持久化事件（服务重启后内存为空时回查）。"""
        from sqlalchemy import select

        from reqradar.kernel.models import Event as EventModel

        session_uuid = _safe_uuid(session_id)
        if session_uuid is None or not self._db_session_factory:
            return []

        statement = select(EventModel).where(EventModel.session_id == session_uuid)
        if event_type:
            statement = statement.where(EventModel.event_type == event_type)
        if level:
            statement = statement.where(EventModel.event_level == level)
        if since is not None:
            statement = statement.where(EventModel.sequence >= since)
        statement = statement.order_by(EventModel.sequence.asc())

        async with self._db_session_factory() as db_session:
            rows = (await db_session.execute(statement)).scalars().all()

        items = [
            {
                "event_id": str(row.event_id),
                "session_id": str(row.session_id),
                "sequence": row.sequence,
                "event_type": row.event_type,
                "event_level": row.event_level,
                "timestamp": row.timestamp.isoformat() if row.timestamp else "",
                "created_at": row.timestamp.isoformat() if row.timestamp else "",
                "producer": row.producer,
                "payload": row.payload or {},
            }
            for row in rows
        ]
        if limit and limit > 0:
            items = items[-limit:]
        return items

    @staticmethod
    def _checkpoint_to_dict(row) -> dict:
        """将 Checkpoint ORM 行转换为与前端 CheckpointRecord 对齐的字典。"""
        created_at = row.created_at.isoformat() if row.created_at else ""
        cp_type = row.type
        return {
            "checkpoint_id": str(row.checkpoint_id),
            "session_id": str(row.session_id),
            "version": row.version,
            "previous_version": row.previous_version,
            "checkpoint_type": cp_type,
            # 保留 type 别名兼容旧调用方
            "type": cp_type,
            "state_summary": row.state_summary or {},
            "diff": row.diff or {},
            "hot_state": row.hot_state or {},
            "wiki_revision": int(getattr(row, "wiki_revision", 0) or 0),
            "metadata": row.metadata_ or {},
            "created_by": row.created_by,
            "created_at": created_at,
        }

    async def list_checkpoints(
        self,
        session_id: str,
        limit: int = 20,
        offset: int = 0,
        checkpoint_type: str | None = None,
    ) -> dict:
        """查询会话检查点版本链（直接读 PG，重启后仍可用）。"""
        from sqlalchemy import func, select

        from reqradar.kernel.models import Checkpoint as CheckpointModel

        session_uuid = _safe_uuid(session_id)
        if session_uuid is None or not self._db_session_factory:
            return {"session_id": session_id, "total": 0, "items": [], "has_more": False}

        filters = [CheckpointModel.session_id == session_uuid]
        if checkpoint_type:
            filters.append(CheckpointModel.type == checkpoint_type)

        async with self._db_session_factory() as db_session:
            total = (
                await db_session.execute(
                    select(func.count()).select_from(CheckpointModel).where(*filters)
                )
            ).scalar() or 0
            rows = (
                (
                    await db_session.execute(
                        select(CheckpointModel)
                        .where(*filters)
                        .order_by(CheckpointModel.version.desc())
                        .offset(offset)
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )

        items = [self._checkpoint_to_dict(row) for row in rows]
        return {
            "session_id": session_id,
            "total": int(total),
            "items": items,
            "has_more": offset + limit < int(total),
        }

    async def _get_checkpoint_row(self, session_id: str, version: int):
        """按会话与版本读取 Checkpoint ORM 行。"""
        from sqlalchemy import select

        from reqradar.kernel.models import Checkpoint as CheckpointModel

        session_uuid = _safe_uuid(session_id)
        if session_uuid is None or not self._db_session_factory:
            return None
        async with self._db_session_factory() as db_session:
            return (
                await db_session.execute(
                    select(CheckpointModel).where(
                        CheckpointModel.session_id == session_uuid,
                        CheckpointModel.version == version,
                    )
                )
            ).scalar_one_or_none()

    async def get_checkpoint(self, session_id: str, version: int) -> dict:
        """查询单个版本的检查点详情。"""
        row = await self._get_checkpoint_row(session_id, version)
        if row is None:
            raise CheckpointNotFoundError(f"Session {session_id} 无版本 {version} 的检查点")
        return self._checkpoint_to_dict(row)

    async def restore_checkpoint(self, session_id: str, version: int) -> dict:
        """从指定检查点恢复会话状态（真正生效：回写状态机、PG 与维度）。"""
        from sqlalchemy import select

        from reqradar.kernel.models import CognitiveSession, DimensionResult

        row = await self._get_checkpoint_row(session_id, version)
        if row is None:
            raise CheckpointNotFoundError(f"Session {session_id} 无版本 {version} 的检查点")

        sm = await self._get(session_id)
        if sm.status in (
            SessionStatus.RUNNING,
            SessionStatus.CHECKPOINTING,
            SessionStatus.CANCELLING,
        ):
            raise RuntimeError("会话正在运行或取消中，无法从检查点恢复")

        cp = self._checkpoint_to_dict(row)
        summary = dict(cp.get("state_summary") or {})
        hot_state = dict(cp.get("hot_state") or {})
        wiki_target_revision = int(cp.get("wiki_revision", 0) or 0)

        # Runtime Wiki 与 Checkpoint revision 对齐（C > R 回滚，C < R fail-fast）
        wiki_restore: dict | None = None
        if _safe_uuid(session_id) is not None and _safe_uuid(sm.state.project_id) is not None:
            try:
                wiki_restore = await self._wiki_service.restore_to_revision(
                    session_id,
                    wiki_target_revision,
                    project_id=sm.state.project_id,
                )
            except WikiNotFoundError:
                wiki_restore = None
            except WikiRevisionMismatchError as exc:
                logger.error(
                    "Runtime Wiki 与检查点 revision 不一致: session=%s target=%s error=%s",
                    session_id,
                    wiki_target_revision,
                    exc.message,
                )
                raise
            except WikiError as exc:
                logger.warning(
                    "Runtime Wiki 对齐失败: session=%s target=%s error=%s",
                    session_id,
                    wiki_target_revision,
                    exc.message,
                )
                raise

        # 优先使用创建检查点时保存的完整 agent 快照，否则由 state_summary 构造
        snapshot = hot_state.get("agent_snapshot")
        if not isinstance(snapshot, dict):
            raw_dims = summary.get("dimension_status") or {}
            dims: dict[str, dict] = {}
            for dim_id, val in raw_dims.items():
                if isinstance(val, dict):
                    dims[dim_id] = val
                else:
                    dims[dim_id] = {
                        "status": str(val),
                        "evidence_ids": [],
                        "draft_content": None,
                    }
            snapshot = {
                "evidence_list": hot_state.get("evidence_list", []),
                "dimension_status": dims,
                "visited_files": hot_state.get("visited_files", []),
                "tool_calls": hot_state.get("tool_calls", []),
                "step_count": int(summary.get("current_step", 0) or 0),
                "_llm_declared_terminal": False,
                "_consecutive_empty_steps": 0,
            }

        old_status = sm.status
        now = datetime.now(UTC)
        state = dict(sm.state.state or {})
        state["agent_snapshot"] = snapshot
        state["resumed_from_checkpoint"] = version
        # 恢复到旧检查点后，旧的最终报告不再有效
        state.pop("final_report_data", None)

        sm.state.state = state
        sm.state.status = SessionStatus.READY
        sm.state.finished_at = None
        sm.state.error_message = None
        sm.state.error_type = None
        sm.state.last_checkpoint_version = version
        sm.state.total_reasoning_steps = int(summary.get("current_step", 0) or 0)
        sm.state.updated_at = now
        sm.state.status_history = list(sm.state.status_history) + [
            {
                "from": old_status.value,
                "to": SessionStatus.READY.value,
                "timestamp": now.isoformat(),
                "reason": f"从检查点 v{version} 恢复",
            }
        ]

        session_uuid = UUID(session_id)
        if self._db_session_factory:
            async with self._db_session_factory() as db_session:
                db_row = (
                    await db_session.execute(
                        select(CognitiveSession).where(CognitiveSession.session_id == session_uuid)
                    )
                ).scalar_one_or_none()
                if db_row is None:
                    raise CheckpointNotFoundError(f"Session 不存在: {session_id}")
                db_row.status = SessionStatus.READY.value
                db_row.state = state
                db_row.finished_at = None
                db_row.error_message = None
                db_row.error_type = None
                db_row.last_checkpoint_version = version
                db_row.total_reasoning_steps = int(summary.get("current_step", 0) or 0)
                db_row.status_history = sm.state.status_history
                db_row.updated_at = now

                # 同步维度结果表，使恢复后的维度面板立即反映检查点状态
                dim_map = snapshot.get("dimension_status") or {}
                existing_dims = {
                    d.dimension_id: d
                    for d in (
                        await db_session.execute(
                            select(DimensionResult).where(
                                DimensionResult.session_id == session_uuid
                            )
                        )
                    )
                    .scalars()
                    .all()
                }
                for dim_id, val in dim_map.items():
                    if isinstance(val, dict):
                        status = str(val.get("status", "pending"))
                        ev_ids = val.get("evidence_ids") or []
                        draft = str(val.get("draft_content") or "")
                    else:
                        status = str(val)
                        ev_ids = []
                        draft = ""
                    dim_row = existing_dims.get(dim_id)
                    if dim_row is None:
                        db_session.add(
                            DimensionResult(
                                session_id=session_uuid,
                                dimension_id=dim_id,
                                status=status,
                                evidence_count=len(ev_ids),
                                summary=draft,
                                detail={"evidence_ids": list(ev_ids)},
                                evaluated_at=now,
                                updated_at=now,
                            )
                        )
                    else:
                        dim_row.status = status
                        dim_row.evidence_count = len(ev_ids)
                        dim_row.summary = draft
                        dim_row.detail = {"evidence_ids": list(ev_ids)}
                        dim_row.evaluated_at = now
                        dim_row.updated_at = now
                await db_session.commit()

        self._publisher.publish(
            session_id=session_id,
            event_type=EventType.SESSION_RESUMED,
            event_level=EventLevel.SESSION,
            producer="session_service",
            payload={
                "checkpoint_version": version,
                "wiki_revision": wiki_target_revision,
                "wiki_rolled_back": bool(wiki_restore and wiki_restore.get("rolled_back")),
            },
        )

        response = {
            "message": f"已从检查点 v{version} 恢复",
            "restored_version": version,
            "status": SessionStatus.READY.value,
            "checkpoint": cp,
            "session": self._to_info(sm),
        }
        if wiki_restore is not None:
            response["wiki"] = wiki_restore["wiki"]
        return response

    async def get_restore_snapshot(self, session_id: str) -> dict | None:
        """获取会话中保存的待恢复 agent 快照（仅恢复后的会话返回）。"""
        try:
            sm = await self._get(session_id)
        except KeyError:
            return None
        state = sm.state.state or {}
        if "resumed_from_checkpoint" not in state:
            return None
        snapshot = state.get("agent_snapshot")
        return snapshot if isinstance(snapshot, dict) else None

    async def get_evidence(
        self,
        session_id: str,
        evidence_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        """获取 Session 的证据列表。

        运行中读取 EVIDENCE_MEMORY 事件；内存无数据时回查 PG EvidenceRecord。
        offset 用于分页，内部取足够窗口后切片返回。
        """
        await self._get(session_id)
        limit = max(1, min(int(limit), 200))
        offset = max(0, int(offset))
        events = self._publisher.get_events(session_id)
        evidence = []
        for evt in events:
            evt_type = getattr(evt.event_type, "value", evt.event_type)
            if evt_type == "EVIDENCE_ADDED":
                payload = evt.payload or {}
                if evidence_type and payload.get("evidence_type") != evidence_type:
                    continue
                evidence.append(payload)

        if not evidence and self._db_session_factory:
            try:
                evidence = await self._query_evidence_from_pg(
                    session_id, evidence_type, limit + offset
                )
            except Exception as e:
                logger.warning("PG 证据查询失败: %s", e, exc_info=True)

        if offset:
            evidence = evidence[offset:]
        return evidence[:limit]

    async def get_evidence_count(
        self, session_id: str, evidence_type: str | None = None
    ) -> int:
        """返回证据总数（用于分页 total，不受单页 200 条上限影响）。"""
        await self._get(session_id)
        events = self._publisher.get_events(session_id)
        count = 0
        for evt in events:
            evt_type = getattr(evt.event_type, "value", evt.event_type)
            if evt_type != "EVIDENCE_ADDED":
                continue
            payload = evt.payload or {}
            if evidence_type and payload.get("evidence_type") != evidence_type:
                continue
            count += 1
        if count > 0 or not self._db_session_factory:
            return count
        session_uuid = _safe_uuid(session_id)
        if session_uuid is None:
            return 0
        try:
            from sqlalchemy import func, select

            from reqradar.kernel.models import EvidenceRecord

            statement = (
                select(func.count())
                .select_from(EvidenceRecord)
                .where(EvidenceRecord.session_id == session_uuid)
            )
            if evidence_type:
                statement = statement.where(EvidenceRecord.type == evidence_type)
            async with self._db_session_factory() as db_session:
                return int((await db_session.execute(statement)).scalar() or 0)
        except Exception as e:
            logger.warning("PG 证据计数失败: %s", e, exc_info=True)
            return 0

    async def _query_evidence_from_pg(
        self, session_id: str, evidence_type: str | None, limit: int
    ) -> list[dict]:
        """从 PG 读取已完成的证据记录。"""
        from sqlalchemy import select

        from reqradar.kernel.models import EvidenceRecord

        session_uuid = _safe_uuid(session_id)
        if session_uuid is None:
            return []
        statement = select(EvidenceRecord).where(EvidenceRecord.session_id == session_uuid)
        if evidence_type:
            statement = statement.where(EvidenceRecord.type == evidence_type)
        statement = statement.order_by(EvidenceRecord.created_at).limit(limit)

        async with self._db_session_factory() as db_session:
            rows = (await db_session.execute(statement)).scalars().all()
        return [self._evidence_row_to_payload(row) for row in rows]

    @staticmethod
    def _evidence_row_to_payload(row) -> dict:
        """将 EvidenceRecord 行转换为 API payload，保留原始 ev id 与创建时间。"""
        detail = dict(getattr(row, "detail", None) or {})
        created_at = getattr(row, "created_at", None)
        created_iso = (
            created_at.isoformat()
            if hasattr(created_at, "isoformat")
            else (str(created_at) if created_at else None)
        )
        return {
            "evidence_id": detail.get("original_evidence_id", row.id),
            "id": row.id,
            "evidence_type": row.type,
            "content": detail.get("full_content", row.content),
            "source_uri": row.source_uri,
            "confidence": row.confidence_level,
            "confidence_score": row.confidence_score,
            "dimension_refs": list(getattr(row, "dimension_refs", None) or []),
            "status": row.status,
            "created_at": created_iso,
        }

    async def get_dimensions(self, session_id: str) -> dict:
        """获取 Session 的维度状态。

        运行中读取最新 DIMENSION_CHANGED 事件；内存无数据时回查 PG。
        """
        sm = await self._get(session_id)
        events = self._publisher.get_events(session_id)
        for evt in reversed(events):
            payload = evt.payload or {}
            if "dimension_status" in payload:
                return payload["dimension_status"]
            if evt.event_type == "DIMENSION_CHANGED":
                return payload

        if self._db_session_factory:
            try:
                dimensions = await self._query_dimensions_from_pg(session_id)
                if dimensions:
                    return dimensions
            except Exception as e:
                logger.warning("PG 维度查询失败: %s", e, exc_info=True)

        if sm.state.last_checkpoint_version > 0:
            return {"status": "available", "version": sm.state.last_checkpoint_version}
        return {"status": "no_data"}

    async def get_dimension_evidence_counts(self, session_id: str) -> dict[str, int]:
        """获取各维度当前的证据计数：运行中读活跃 Agent，结束后回查 PG。"""
        active_agent = self._active_agents.get(session_id)
        if active_agent is not None:
            tracker = getattr(active_agent, "dimension_tracker", None)
            dim_states = getattr(tracker, "dimensions", None)
            if isinstance(dim_states, dict) and dim_states:
                return {
                    dim_id: len(getattr(state, "evidence_ids", None) or [])
                    for dim_id, state in dim_states.items()
                }

        if self._db_session_factory:
            from sqlalchemy import select

            from reqradar.kernel.models import DimensionResult

            session_uuid = _safe_uuid(session_id)
            if session_uuid is not None:
                try:
                    statement = select(DimensionResult).where(
                        DimensionResult.session_id == session_uuid
                    )
                    async with self._db_session_factory() as db_session:
                        rows = (await db_session.execute(statement)).scalars().all()
                    return {row.dimension_id: int(row.evidence_count or 0) for row in rows}
                except Exception as e:
                    logger.warning("PG 维度证据计数查询失败: %s", e, exc_info=True)

        return {}

    async def _query_dimensions_from_pg(self, session_id: str) -> dict:
        """从 PG 读取七维状态。"""
        from sqlalchemy import select

        from reqradar.kernel.models import DimensionResult

        session_uuid = _safe_uuid(session_id)
        if session_uuid is None:
            return {}
        statement = select(DimensionResult).where(DimensionResult.session_id == session_uuid)
        async with self._db_session_factory() as db_session:
            rows = (await db_session.execute(statement)).scalars().all()
        return {row.dimension_id: row.status for row in rows}

    async def _run_analysis(
        self,
        session_id: str,
        agent,
        llm_client,
        tool_registry,
        config=None,
        section_descriptions=None,
        project_memory=None,
        requirement_text: str | None = None,
        resume_from: int | None = None,
    ) -> None:
        """异步执行分析，完成后驱动状态转换。"""
        from reqradar.cognitive_rt.cognition.runner import run_react_analysis

        async def _progress_callback(step: int, dimensions: dict) -> None:
            """将当前步数和工具调用次数写入内存 RuntimeState（持久化在完成时统一执行）。"""
            try:
                sm = await self._get(session_id)
                sm.state.total_reasoning_steps = step
                sm.state.total_tool_calls = len(getattr(agent, "tool_call_history", []))
                sm.state.updated_at = datetime.now(UTC)
            except Exception as e:
                logger.debug("分析进度更新失败: session=%s, error=%s", session_id, e)

        try:
            report_data = await run_react_analysis(
                agent=agent,
                llm_client=llm_client,
                tool_registry=tool_registry,
                config=config,
                section_descriptions=section_descriptions,
                project_memory=project_memory,
                requirement_text=requirement_text,
                session_id=session_id,
                event_publisher=self._publisher,
                checkpoint_mgr=self._checkpoint_mgr,
                checkpoint_storage=self._checkpoint_storage,
                progress_callback=_progress_callback,
                on_checkpoint=self._on_analysis_checkpoint,
                db_session_factory=self._db_session_factory,
                knowledge_client=self._knowledge_client,
                wiki_service=self._wiki_service,
                defer_knowledge_outbox=True,
            )

            # 取消/失败竞态：Runner 返回后必须重新确认 Session 仍可完成
            sm = await self._get(session_id)
            if sm.status in _TERMINAL_STATUSES:
                logger.info(
                    "Session 已处于终态 %s，跳过完成持久化: %s",
                    sm.status.value,
                    session_id,
                )
                await self._drain_quietly(session_id)
                return

            # 关键持久化失败必须阻止 SESSION_COMPLETED
            await self._publisher.drain(session_id)
            await self._checkpoint_storage.drain(session_id)

            # 与 cancel() 串行化，避免状态检查与完成提交交错
            async with self._session_lock(session_id):
                sm = await self._get(session_id)
                if sm.status in _TERMINAL_STATUSES:
                    logger.info(
                        "Session 已处于终态 %s，跳过完成持久化: %s",
                        sm.status.value,
                        session_id,
                    )
                    return
                finalized = await self._finalize_completed_session(session_id, agent, report_data)
                if not finalized:
                    return
                await self.complete(session_id, persist=False)
        except Exception as e:
            logger.error("Runner 执行异常: %s", e, exc_info=True)
            await self._drain_quietly(session_id)
            try:
                await self.fail(session_id, str(e), error_type=type(e).__name__)
            except Exception:
                logger.error("Session fail 转换也失败: session=%s", session_id, exc_info=True)
        finally:
            self._active_agents.pop(session_id, None)
            if session_id not in self._sessions:
                try:
                    await self._publisher.drain(session_id)
                except Exception as e:
                    logger.warning("终态事件重试持久化失败: session=%s error=%s", session_id, e)
                else:
                    self._publisher.clear(session_id)

    async def _drain_quietly(self, session_id: str | None = None) -> None:
        """失败路径尽力清空待持久化任务，不掩盖原始异常。"""
        for drain in (self._publisher.drain, self._checkpoint_storage.drain):
            try:
                await drain(session_id)
            except Exception as e:
                logger.debug("失败路径 drain 异常: %s", e)

    async def _finalize_completed_session(self, session_id: str, agent, report_data: dict) -> bool:
        """在单一事务中完成 Session、证据与七维状态的持久化。

        完成字段使用带终态条件的单次 UPDATE；只有命中 1 行才继续写入证据和
        维度，否则整体回滚。Evidence 使用 uuid5(session_id:ev_id) 主键做
        select-then-insert/update，Dimension 按 (session_id, dimension_id)
        做 select-then-insert/update。
        """
        from sqlalchemy import select

        from reqradar.cognitive_rt.cognition.evidence import (
            confidence_to_score,
            normalize_evidence_type,
        )
        from reqradar.kernel.models import CognitiveSession

        sm = await self._get(session_id)
        if sm.status in _TERMINAL_STATUSES:
            logger.info(
                "Session 已处于终态 %s，拒绝完成持久化: %s",
                sm.status.value,
                session_id,
            )
            return False

        snapshot = agent.get_context_snapshot()
        now = datetime.now(UTC)
        step_count = agent.step_count
        tool_count = len(agent.tool_call_history)

        if not self._db_session_factory:
            self._apply_completion_to_memory(sm, snapshot, report_data, step_count, tool_count, now)
            return True

        session_uuid = UUID(session_id)
        async with self._db_session_factory() as db_session:
            row = (
                await db_session.execute(
                    select(
                        CognitiveSession.status,
                        CognitiveSession.state,
                        CognitiveSession.config,
                        CognitiveSession.started_at,
                        CognitiveSession.last_checkpoint_version,
                    ).where(CognitiveSession.session_id == session_uuid)
                )
            ).one_or_none()
        if row is None:
            raise RuntimeError(f"Session 持久化记录不存在: {session_id}")

        db_status, db_state, db_config, db_started_at, db_checkpoint_version = row
        if db_status in _TERMINAL_STATUS_VALUES:
            logger.info(
                "PG Session 已处于终态 %s，拒绝完成持久化: %s",
                db_status,
                session_id,
            )
            return False

        state = dict(db_state or {})
        state["final_report_data"] = report_data
        state["agent_snapshot"] = snapshot

        config = dict(db_config or {})
        config.update(dict(sm.state.config or {}))

        status_history = [dict(entry) for entry in sm.state.status_history]
        status_history.append(
            {
                "from": sm.status.value,
                "to": SessionStatus.COMPLETED.value,
                "timestamp": now.isoformat(),
                "reason": "推理正常结束",
            }
        )

        evidence_items: list[dict] = []
        for evidence in agent.evidence_collector.evidences:
            mapped_type = normalize_evidence_type(evidence.type)
            evidence_items.append(
                {
                    "id": uuid5(NAMESPACE_URL, f"{session_id}:{evidence.id}").hex,
                    "type": mapped_type,
                    "confidence_score": confidence_to_score(evidence.confidence),
                    "confidence_level": evidence.confidence,
                    "source_context_kind": _SOURCE_CONTEXT_KIND.get(
                        mapped_type, "INFERRED_KNOWLEDGE"
                    ),
                    "source_uri": evidence.source,
                    "content": evidence.content[:200],
                    "detail": {
                        "original_evidence_id": evidence.id,
                        "agent_evidence_type": evidence.type,
                        "full_content": evidence.content,
                    },
                    "dimension_refs": list(evidence.dimensions),
                }
            )

        dimensions: dict[str, dict] = {}
        for dimension_id, dimension_state in agent.dimension_tracker.dimensions.items():
            dimensions[dimension_id] = {
                "status": dimension_state.status.value,
                "evidence_count": len(dimension_state.evidence_ids),
                "summary": str(dimension_state.draft_content or ""),
                "evidence_ids": list(dimension_state.evidence_ids),
            }

        prepared = {
            "session_uuid": session_uuid,
            "session_id": session_id,
            "project_id": str(sm.state.project_id or ""),
            "state": state,
            "config": config,
            "status_history": status_history,
            "total_reasoning_steps": step_count,
            "total_tool_calls": tool_count,
            "last_checkpoint_version": max(
                db_checkpoint_version or 0, sm.state.last_checkpoint_version
            ),
            "started_at": sm.state.started_at or db_started_at,
            "finished_at": now,
            "updated_at": now,
            "evidence_items": evidence_items,
            "dimensions": dimensions,
            "knowledge_candidates": list(
                getattr(agent, "_pending_knowledge_candidates", None) or []
            ),
        }

        committed = await self._commit_completion(session_id, prepared)
        if not committed:
            return False

        # Session 完成 → 冻结 Runtime Wiki（冻结后拒绝写入，保留只读与提炼）
        try:
            await self._wiki_service.freeze_wiki(session_id)
        except Exception as e:
            logger.debug("Runtime Wiki 冻结跳过: session=%s error=%s", session_id, e)

        self._apply_completion_to_memory(
            sm,
            snapshot,
            report_data,
            step_count,
            tool_count,
            now,
            config=prepared["config"],
            state=prepared["state"],
        )
        return True

    async def _commit_completion(self, session_id: str, prepared: dict) -> bool:
        """带状态条件地提交完成字段，并在同一事务内写入证据与维度。"""
        from sqlalchemy import select, update

        from reqradar.kernel.enums import EvidenceStatus
        from reqradar.kernel.models import (
            CognitiveSession,
            DimensionResult,
            EvidenceRecord,
            RuntimeWiki,
        )

        session_uuid = prepared["session_uuid"]
        async with self._db_session_factory() as db_session:
            result = await db_session.execute(
                update(CognitiveSession)
                .where(CognitiveSession.session_id == session_uuid)
                .where(CognitiveSession.status.notin_(list(_TERMINAL_STATUS_VALUES)))
                .values(
                    status=SessionStatus.COMPLETED.value,
                    state=prepared["state"],
                    config=prepared["config"],
                    status_history=prepared["status_history"],
                    total_reasoning_steps=prepared["total_reasoning_steps"],
                    total_tool_calls=prepared["total_tool_calls"],
                    last_checkpoint_version=prepared["last_checkpoint_version"],
                    started_at=prepared["started_at"],
                    finished_at=prepared["finished_at"],
                    updated_at=prepared["updated_at"],
                )
            )
            if result.rowcount != 1:
                logger.info("Session 状态已被其他事务改变，回滚完成写入: %s", session_id)
                await db_session.rollback()
                return False

            existing_evidence_result = await db_session.execute(
                select(EvidenceRecord).where(EvidenceRecord.session_id == session_uuid)
            )
            existing_evidence = {
                record.id: record for record in existing_evidence_result.scalars().all()
            }

            for item in prepared["evidence_items"]:
                record = existing_evidence.get(item["id"])
                if record is None:
                    record = EvidenceRecord(id=item["id"], session_id=session_uuid)
                    db_session.add(record)
                    existing_evidence[item["id"]] = record

                record.type = item["type"]
                record.status = EvidenceStatus.DISCOVERED.value
                record.confidence_score = item["confidence_score"]
                record.confidence_level = item["confidence_level"]
                record.confidence_basis = "agent_evidence"
                record.source_context_kind = item["source_context_kind"]
                record.source_uri = item["source_uri"]
                record.source_display_name = item["source_uri"][:256]
                record.content = item["content"]
                record.detail = item["detail"]
                record.dimension_refs = item["dimension_refs"]
                record.verified_by = ""
                record.updated_at = prepared["updated_at"]

            existing_dimension_result = await db_session.execute(
                select(DimensionResult).where(DimensionResult.session_id == session_uuid)
            )
            existing_dimensions = {
                record.dimension_id: record for record in existing_dimension_result.scalars().all()
            }

            for dimension_id, dimension in prepared["dimensions"].items():
                record = existing_dimensions.get(dimension_id)
                if record is None:
                    record = DimensionResult(session_id=session_uuid, dimension_id=dimension_id)
                    db_session.add(record)
                    existing_dimensions[dimension_id] = record
                record.status = dimension["status"]
                record.evidence_count = dimension["evidence_count"]
                record.summary = dimension["summary"]
                record.detail = {"evidence_ids": dimension["evidence_ids"]}
                record.evaluated_at = prepared["updated_at"]
                record.updated_at = prepared["updated_at"]

            # 知识候选 outbox 与 Session 完成同事务写入：Session 完成失败则候选不落库。
            candidates = prepared.get("knowledge_candidates") or []
            if candidates:
                from reqradar.cognitive_rt.cognition.knowledge_precipitator import (
                    enqueue_candidate_outbox,
                )

                project_id_raw = str(prepared.get("project_id") or "")
                if project_id_raw:
                    await enqueue_candidate_outbox(
                        db_session,
                        candidates,
                        project_id=project_id_raw,
                        session_id=session_id,
                    )

            # Runtime Wiki 冻结与 Session 完成同事务：崩溃/失败不会留下“已完成但未冻结”。
            await db_session.execute(
                update(RuntimeWiki)
                .where(
                    RuntimeWiki.session_id == session_uuid,
                    RuntimeWiki.frozen_at.is_(None),
                )
                .values(frozen_at=prepared["updated_at"], updated_at=prepared["updated_at"])
            )

            await db_session.commit()
        return True

    @staticmethod
    def _apply_completion_to_memory(
        sm,
        snapshot: dict,
        report_data: dict,
        step_count: int,
        tool_count: int,
        now: datetime,
        *,
        config: dict | None = None,
        state: dict | None = None,
    ) -> None:
        """仅在完成写入成功后更新内存状态，避免失败时残留报告数据。"""
        sm.state.state = dict(state if state is not None else (sm.state.state or {}))
        sm.state.state["final_report_data"] = report_data
        sm.state.state["agent_snapshot"] = snapshot
        if config is not None:
            sm.state.config = dict(config)
        sm.state.total_reasoning_steps = step_count
        sm.state.total_tool_calls = tool_count
        sm.state.updated_at = now

    async def _on_analysis_complete(self, session_id: str) -> None:
        """Runner 完成回调。"""
        try:
            sm = await self._get(session_id)
            # 若 Session 已处于终态（CANCELLED/FAILED），不再转换
            if sm.status in (SessionStatus.CANCELLED, SessionStatus.FAILED):
                logger.info(
                    "Session 已处于终态 %s，跳过 complete 转换: %s", sm.status.value, session_id
                )
                return
            await self.complete(session_id)
        except Exception as e:
            logger.error("Session complete 转换失败: session=%s, error=%s", session_id, e)

    async def _on_analysis_fail(self, session_id: str, error_message: str) -> None:
        """Runner 失败回调。"""
        try:
            await self.fail(session_id, error_message)
        except Exception as e:
            logger.error("Session fail 转换失败: session=%s, error=%s", session_id, e)

    async def _on_analysis_checkpoint(
        self,
        session_id: str,
        checkpoint_type,
        version: int,
    ) -> None:
        """Runner Checkpoint 回调 — 驱动 RUNNING → CHECKPOINTING → RUNNING 转换。"""
        try:
            sm = await self._get(session_id)
            if sm.status == SessionStatus.RUNNING:
                sm.transition(SessionStatus.CHECKPOINTING)
                sm.state.last_checkpoint_version = version
                sm.transition(SessionStatus.RUNNING)
            self._publisher.publish(
                session_id=session_id,
                event_type=EventType.SESSION_CHECKPOINTED,
                event_level=EventLevel.SESSION,
                producer="session_service",
                payload={
                    "version": version,
                    "checkpoint_type": checkpoint_type.value
                    if hasattr(checkpoint_type, "value")
                    else str(checkpoint_type),
                },
            )
        except Exception as e:
            logger.error("Checkpoint 回调状态转换失败: session=%s, error=%s", session_id, e)

    async def _get(self, session_id: str) -> SessionStateMachine:
        """获取 Session 状态机。

        先查内存缓存，未找到则从 PG 异步加载。
        """
        if session_id in self._sessions:
            return self._sessions[session_id]

        # 尝试从 PG 异步加载（在线程池中执行同步查询，避免阻塞事件循环）
        if self._sync_db_session_factory:
            try:
                sm = await self._load_from_pg(session_id)
                if sm:
                    # 终态 Session 不常驻内存，按需从 PG 加载
                    if sm.status not in _TERMINAL_STATUSES:
                        self._sessions[session_id] = sm
                    # 已存在的 Session 可能保留历史事件：对齐事件序号，避免重启/恢复后 UNIQUE 冲突
                    await self._publisher.ensure_session_sequence(session_id)
                    return sm
            except Exception as e:
                logger.debug("从 PG 加载 Session 失败: %s", e)

        raise KeyError(f"Session 不存在: {session_id}")

    async def _load_from_pg(self, session_id: str) -> SessionStateMachine | None:
        """异步从 PG 加载 Session（用于 get 查询）。

        使用 asyncio.to_thread 将同步 PG 查询放到线程池中执行，
        避免阻塞 asyncio 事件循环。
        """
        try:
            return await asyncio.to_thread(self._pg_query_sync, session_id)
        except Exception as e:
            logger.debug("PG 异步加载失败: %s", e)
            return None

    def _pg_query_sync(self, session_id: str) -> SessionStateMachine | None:
        """在线程中执行同步 PG 查询（由 asyncio.to_thread 调度）。"""
        if not self._sync_db_session_factory:
            return None
        try:
            from sqlalchemy import select

            from reqradar.cognitive_rt.runtime.session import (
                RuntimeState,
                SessionStateMachine,
            )
            from reqradar.kernel.models import CognitiveSession

            # 复用注入的同步会话工厂，避免每次查询都新建 engine
            with self._sync_db_session_factory() as db_session:
                session_uuid = _safe_uuid(session_id)
                if session_uuid is None:
                    return None
                result = db_session.execute(
                    select(CognitiveSession).where(CognitiveSession.session_id == session_uuid)
                )
                row = result.scalar_one_or_none()

                if row:
                    state = RuntimeState(
                        session_id=str(row.session_id),
                        project_id=str(row.project_id) if row.project_id else "",
                        user_id=str(row.user_id) if row.user_id else "",
                        status=SessionStatus(row.status),
                        created_at=row.created_at or datetime.now(UTC),
                        updated_at=getattr(row, "updated_at", None) or datetime.now(UTC),
                        started_at=getattr(row, "started_at", None),
                        finished_at=getattr(row, "finished_at", None),
                        config=getattr(row, "config", None) or {},
                        state=getattr(row, "state", None) or {},
                        error_message=getattr(row, "error_message", None),
                        last_checkpoint_version=getattr(row, "last_checkpoint_version", 0) or 0,
                        total_reasoning_steps=getattr(row, "total_reasoning_steps", 0) or 0,
                        total_tool_calls=getattr(row, "total_tool_calls", 0) or 0,
                        status_history=getattr(row, "status_history", None) or [],
                    )
                    return SessionStateMachine(state)
            return None
        except Exception as e:
            logger.debug("PG 同步查询失败: %s", e)
            return None

    async def get_project_repo_path(self, project_id: str) -> str | None:
        """异步查询项目仓库路径（用于 Runner 工具注入）。

        在线程池中执行同步 PG 查询，避免阻塞事件循环。
        """
        if not self._sync_db_session_factory or not project_id:
            return None
        try:
            return await asyncio.to_thread(self._query_project_repo_path_sync, project_id)
        except Exception as e:
            logger.debug("查询 Project.repo_path 失败: %s", e)
            return None

    async def get_project_documents(
        self,
        project_id: str,
        raw_context_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """查询项目已摄取文档（RawContext + Chunks），供非代码分析读取。

        raw_context_ids 非空时只加载本次需求绑定的文档，避免全量注入项目文档。
        """
        if not self._sync_db_session_factory or not project_id:
            return []
        try:
            return await asyncio.to_thread(
                self._query_project_documents_sync, project_id, raw_context_ids
            )
        except Exception as e:
            logger.debug("查询项目文档失败: %s", e)
            return []

    async def get_analysis_documents(
        self,
        project_id: str,
        *,
        raw_context_ids: list[str] | None = None,
        requirement_raw_context_ids: list[str] | None = None,
        query: str = "",
        query_vector: list[float] | None = None,
        max_main_chunks: int = 24,
        attachment_limit: int = 6,
    ) -> list[dict[str, Any]]:
        """组装分析上下文文档：绑定需求优先加载，补充附件按向量+关键词按需检索。

        未绑定 raw_context_ids 的旧会话默认不再全量注入项目文档，可通过
        ANALYSIS_FULL_PROJECT_DOCUMENTS_ENABLED=true 兼容回退。
        """
        if not self._sync_db_session_factory or not project_id:
            return []
        try:
            return await asyncio.to_thread(
                self._query_analysis_documents_sync,
                project_id,
                raw_context_ids,
                requirement_raw_context_ids,
                query,
                query_vector,
                max_main_chunks,
                attachment_limit,
            )
        except Exception as e:
            logger.debug("查询分析文档上下文失败: %s", e)
            return []

    async def get_requirement_code_evidence(
        self,
        project_id: str,
        requirement_document_id: Any,
        *,
        knowledge_client: Any = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """读取需求最新已发布版本对应的已确认研发资产与代码证据（失败降级为空）。"""
        if not self._sync_db_session_factory or not project_id or requirement_document_id in (None, ""):
            return []
        from reqradar.cognitive_rt.cognition.requirement_code_evidence import (
            collect_requirement_code_evidence,
        )

        try:
            return await collect_requirement_code_evidence(
                sync_db_session_factory=self._sync_db_session_factory,
                knowledge_client=knowledge_client,
                project_id=project_id,
                requirement_document_id=requirement_document_id,
                limit=limit,
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("查询需求代码证据失败: %s", e)
            return []

    def _query_analysis_documents_sync(
        self,
        project_id: str,
        raw_context_ids: list[str] | None,
        requirement_raw_context_ids: list[str] | None,
        query: str,
        query_vector: list[float] | None,
        max_main_chunks: int,
        attachment_limit: int,
    ) -> list[dict[str, Any]]:
        from sqlalchemy import select

        from reqradar.cognitive_rt.cognition.project_documents import (
            full_project_documents_enabled,
        )
        from reqradar.ingestion.requirement_retrieval import retrieve_requirement_chunks_sync
        from reqradar.kernel.models import Chunk, RawContext

        project_uuid = _safe_uuid(project_id)
        if project_uuid is None:
            return []
        if raw_context_ids is None:
            if not full_project_documents_enabled():
                return []
            return self._query_project_documents_sync(project_id, None)
        bound_ids = [
            parsed
            for parsed in (_safe_uuid(str(item)) for item in raw_context_ids)
            if parsed is not None
        ]
        if not bound_ids:
            return []
        main_limit = max(1, int(max_main_chunks))
        attach_limit = max(1, int(attachment_limit))
        query_text = str(query or "").strip()
        effective_vector = query_vector
        if effective_vector is None and query_text:
            effective_vector = _compute_query_vector(query_text)

        with self._sync_db_session_factory() as db_session:
            raw_rows = db_session.execute(
                select(
                    RawContext.id,
                    RawContext.original_filename,
                    RawContext.content_hash,
                    RawContext.metadata_,
                )
                .where(
                    RawContext.project_id == project_uuid,
                    RawContext.type == "document",
                    RawContext.id.in_(bound_ids),
                )
                .order_by(RawContext.ingested_at.desc())
            ).all()
            if not raw_rows:
                return []
            doc_meta: dict[Any, dict[str, Any]] = {}
            for row_id, filename, content_hash, metadata in raw_rows:
                role = metadata.get("role") if isinstance(metadata, dict) else None
                doc_meta[row_id] = {
                    "raw_context_id": str(row_id),
                    "filename": filename or "document",
                    "content_hash": content_hash or "",
                    "role": role or "requirement",
                }
            if requirement_raw_context_ids is not None:
                main_ids = {
                    parsed
                    for parsed in (
                        _safe_uuid(str(item)) for item in requirement_raw_context_ids
                    )
                    if parsed is not None
                }
                main_ids &= set(doc_meta)
            else:
                attachment_roles = {
                    row_id for row_id, meta in doc_meta.items() if meta["role"] == "attachment"
                }
                main_ids = set(doc_meta) - attachment_roles
            attachment_ids = set(doc_meta) - main_ids

            main_chunks: dict[Any, list[dict[str, Any]]] = {}
            if main_ids:
                chunk_rows = db_session.execute(
                    select(
                        Chunk.id,
                        Chunk.raw_context_id,
                        Chunk.content,
                        Chunk.section_path,
                        Chunk.page_number,
                        Chunk.position,
                    )
                    .where(
                        Chunk.project_id == project_uuid,
                        Chunk.raw_context_id.in_(main_ids),
                        Chunk.is_stale.is_(False),
                    )
                    .order_by(Chunk.raw_context_id, Chunk.position)
                    .limit(4000)
                ).all()
                all_main_chunks = [
                    {
                        "chunk_id": str(chunk_id),
                        "raw_context_id": str(raw_id),
                        "content": content or "",
                        "section_path": section_path,
                        "page_number": page_number,
                        "position": int(position or 0),
                        "content_hash": doc_meta[raw_id]["content_hash"],
                    }
                    for chunk_id, raw_id, content, section_path, page_number, position in chunk_rows
                    if raw_id in doc_meta
                ]
                if len(all_main_chunks) <= main_limit:
                    for chunk in all_main_chunks:
                        raw_uuid = _safe_uuid(chunk["raw_context_id"])
                        if raw_uuid is not None:
                            main_chunks.setdefault(raw_uuid, []).append(chunk)
                else:
                    ranked = retrieve_requirement_chunks_sync(
                        db_session,
                        project_id=str(project_uuid),
                        raw_context_ids=[str(raw_id) for raw_id in main_ids],
                        query=query_text,
                        query_vector=effective_vector,
                        limit=main_limit,
                    )
                    selected: list[dict[str, Any]] = []
                    for item in ranked:
                        raw_uuid = _safe_uuid(str(item.get("raw_context_id") or ""))
                        if raw_uuid is None or raw_uuid not in doc_meta:
                            continue
                        selected.append(
                            {
                                "chunk_id": item.get("chunk_id"),
                                "raw_context_id": item.get("raw_context_id"),
                                "content": item.get("content") or "",
                                "section_path": item.get("section_path"),
                                "page_number": item.get("page_number"),
                                "position": int(item.get("position") or 0),
                                "content_hash": item.get("content_hash")
                                or doc_meta[raw_uuid]["content_hash"],
                                "score": item.get("score"),
                            }
                        )
                    if not selected:
                        selected = all_main_chunks[:main_limit]
                    selected.sort(
                        key=lambda chunk: (
                            int(chunk.get("position") or 0),
                            str(chunk.get("chunk_id") or ""),
                        )
                    )
                    for chunk in selected:
                        raw_uuid = _safe_uuid(str(chunk.get("raw_context_id") or ""))
                        if raw_uuid is not None:
                            main_chunks.setdefault(raw_uuid, []).append(chunk)

            attachment_chunks: dict[Any, list[dict[str, Any]]] = {}
            if attachment_ids and (query_text or effective_vector):
                ranked_attachments = retrieve_requirement_chunks_sync(
                    db_session,
                    project_id=str(project_uuid),
                    raw_context_ids=[str(raw_id) for raw_id in attachment_ids],
                    query=query_text,
                    query_vector=effective_vector,
                    limit=attach_limit,
                )
                for item in ranked_attachments:
                    raw_uuid = _safe_uuid(str(item.get("raw_context_id") or ""))
                    if raw_uuid is None or raw_uuid not in doc_meta:
                        continue
                    entry = dict(item)
                    if not entry.get("content_hash"):
                        entry["content_hash"] = doc_meta[raw_uuid]["content_hash"]
                    attachment_chunks.setdefault(raw_uuid, []).append(entry)

            result: list[dict[str, Any]] = []
            for row_id, _, _, _ in raw_rows:
                if row_id in main_chunks:
                    meta = dict(doc_meta[row_id])
                    meta["role"] = "requirement"
                    meta["chunks"] = main_chunks[row_id]
                    result.append(meta)
            for row_id, _, _, _ in raw_rows:
                if row_id in attachment_chunks:
                    meta = dict(doc_meta[row_id])
                    meta["role"] = "attachment"
                    meta["chunks"] = attachment_chunks[row_id]
                    result.append(meta)
            return result

    def _query_project_documents_sync(
        self,
        project_id: str,
        raw_context_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        try:
            from sqlalchemy import select

            from reqradar.kernel.models import Chunk, RawContext

            project_uuid = _safe_uuid(project_id)
            if project_uuid is None:
                return []
            bound_ids = [
                parsed
                for parsed in (_safe_uuid(str(item)) for item in (raw_context_ids or []))
                if parsed is not None
            ]
            with self._sync_db_session_factory() as db_session:
                raw_stmt = select(
                    RawContext.id,
                    RawContext.original_filename,
                    RawContext.content_hash,
                    RawContext.metadata_,
                ).where(
                    RawContext.project_id == project_uuid,
                    RawContext.type == "document",
                )
                if raw_context_ids is not None:
                    if not bound_ids:
                        return []
                    raw_stmt = raw_stmt.where(RawContext.id.in_(bound_ids))
                raw_rows = db_session.execute(
                    raw_stmt.order_by(RawContext.ingested_at.desc())
                ).all()
                if not raw_rows:
                    return []
                raw_ids = [row[0] for row in raw_rows]
                chunk_rows = db_session.execute(
                    select(
                        Chunk.raw_context_id,
                        Chunk.content,
                        Chunk.section_path,
                        Chunk.page_number,
                        Chunk.position,
                    )
                    .where(
                        Chunk.project_id == project_uuid,
                        Chunk.raw_context_id.in_(raw_ids),
                        Chunk.is_stale.is_(False),
                    )
                    .order_by(Chunk.raw_context_id, Chunk.position)
                ).all()
                chunks_by_raw: dict[Any, list[dict[str, Any]]] = {}
                for raw_id, content, section_path, page_number, position in chunk_rows:
                    chunks_by_raw.setdefault(raw_id, []).append(
                        {
                            "content": content or "",
                            "section_path": section_path,
                            "page_number": page_number,
                            "position": position,
                        }
                    )
                return [
                    {
                        "raw_context_id": str(row[0]),
                        "filename": row[1] or "document",
                        "content_hash": row[2] or "",
                        "role": (row[3] or {}).get("role") if isinstance(row[3], dict) else None,
                        "chunks": chunks_by_raw.get(row[0], []),
                    }
                    for row in raw_rows
                ]
        except Exception as e:
            logger.debug("PG 查询项目文档失败: %s", e)
            return []

    def _query_project_repo_path_sync(self, project_id: str) -> str | None:
        """同步查询 Project.repo_path（由 asyncio.to_thread 调度）。"""
        try:
            from sqlalchemy import select

            from reqradar.kernel.models import Project

            project_uuid = _safe_uuid(project_id)
            if project_uuid is None:
                return None
            with self._sync_db_session_factory() as db_session:
                result = db_session.execute(
                    select(Project.repo_path).where(Project.id == project_uuid)
                )
                row = result.one_or_none()
                return row[0] if row else None
        except Exception as e:
            logger.debug("PG 查询 Project.repo_path 失败: %s", e)
            return None

    def _update_pg_status_sync(
        self,
        session_id: str,
        status: SessionStatus,
        snapshot=None,
    ) -> None:
        """同步更新 PG 中的 Session 终态（由 asyncio.to_thread 调度）。"""
        if not self._sync_db_session_factory:
            return
        try:
            from sqlalchemy import update

            from reqradar.kernel.models import CognitiveSession

            # 复用注入的同步会话工厂，避免每次更新都新建 engine
            session_uuid = _safe_uuid(session_id)
            if session_uuid is None:
                raise ValueError(f"非法 Session ID: {session_id}")
            with self._sync_db_session_factory() as db_session:
                now = datetime.now(UTC)
                values: dict = {"status": status.value, "updated_at": now}
                if status == SessionStatus.COMPLETED:
                    values["finished_at"] = now
                if snapshot is not None:
                    values.update(
                        status_history=list(snapshot.status_history or []),
                        error_message=snapshot.error_message,
                        error_type=snapshot.error_type,
                        total_reasoning_steps=snapshot.total_reasoning_steps,
                        total_tool_calls=snapshot.total_tool_calls,
                        last_checkpoint_version=snapshot.last_checkpoint_version,
                        finished_at=snapshot.finished_at or values.get("finished_at"),
                    )
                    if snapshot.started_at is not None:
                        values["started_at"] = snapshot.started_at
                db_session.execute(
                    update(CognitiveSession)
                    .where(CognitiveSession.session_id == session_uuid)
                    .values(**values)
                )
                db_session.commit()
                logger.debug("PG 状态更新成功: session=%s, status=%s", session_id, status.value)
        except Exception as e:
            logger.error("PG 状态更新失败: session=%s, error=%s", session_id, e, exc_info=True)
            raise

    def _to_info(self, sm: SessionStateMachine) -> SessionInfo:
        """转换为 SessionInfo。"""
        config = dict(sm.state.config or {})
        report_data = sm.state.state.get("final_report_data")
        return SessionInfo(
            session_id=sm.state.session_id,
            project_id=sm.state.project_id,
            user_id=sm.state.user_id,
            status=sm.status,
            created_at=sm.state.created_at,
            started_at=sm.state.started_at,
            finished_at=sm.state.finished_at,
            total_reasoning_steps=sm.state.total_reasoning_steps,
            total_tool_calls=sm.state.total_tool_calls,
            last_checkpoint_version=sm.state.last_checkpoint_version,
            requirement_text=str(config.get("requirement_text", "") or ""),
            config=config,
            error_message=sm.state.error_message,
            report_data=report_data if isinstance(report_data, dict) else None,
        )

    async def _persist_session_to_pg(
        self,
        session_id: str,
        project_id: str,
        user_id: str,
        status: SessionStatus,
        config: dict | None,
    ) -> None:
        """将 Session 持久化到 PostgreSQL。"""
        try:
            from reqradar.kernel.models import CognitiveSession

            async with self._db_session_factory() as db_session:
                db_session.add(
                    CognitiveSession(
                        session_id=UUID(session_id),
                        project_id=_safe_uuid(project_id),
                        user_id=_safe_uuid(user_id),
                        status=status.value,
                        config=config or {},
                    )
                )
                await db_session.commit()
        except Exception as e:
            logger.warning("Session PG 持久化失败: %s", e, exc_info=True)

    async def load_active_sessions(self) -> int:
        """从 PG 加载活跃 Session 到内存缓存。

        服务启动时调用，恢复之前未完成的 Session。

        Returns:
            加载的 Session 数量
        """
        if not self._db_session_factory:
            logger.debug("无 db_session_factory，跳过 Session 恢复")
            return 0

        try:
            from sqlalchemy import func, select

            from reqradar.kernel.models import Checkpoint as CheckpointModel
            from reqradar.kernel.models import CognitiveSession
            from reqradar.kernel.models import Event as EventModel

            # 查询非终态的 Session
            terminal_statuses = {
                SessionStatus.COMPLETED.value,
                SessionStatus.FAILED.value,
                SessionStatus.CANCELLED.value,
                SessionStatus.TIMEOUT.value,
                SessionStatus.ABORTED.value,
            }

            async with self._db_session_factory() as db_session:
                result = await db_session.execute(
                    select(CognitiveSession).where(
                        CognitiveSession.status.notin_(terminal_statuses)
                    )
                )
                rows = result.scalars().all()

                loaded_count = 0
                for row in rows:
                    session_id = str(row.session_id)
                    if session_id not in self._sessions:
                        # 重建状态机
                        from reqradar.cognitive_rt.runtime.session import (
                            RuntimeState,
                            SessionStateMachine,
                        )

                        state = RuntimeState(
                            session_id=session_id,
                            project_id=str(row.project_id) if row.project_id else "",
                            user_id=str(row.user_id) if row.user_id else "",
                            status=SessionStatus(row.status),
                            created_at=row.created_at or datetime.now(UTC),
                            updated_at=row.updated_at or datetime.now(UTC),
                            started_at=getattr(row, "started_at", None),
                            finished_at=getattr(row, "finished_at", None),
                            config=getattr(row, "config", None) or {},
                            state=getattr(row, "state", None) or {},
                            error_message=getattr(row, "error_message", None),
                            last_checkpoint_version=getattr(row, "last_checkpoint_version", 0) or 0,
                            total_reasoning_steps=getattr(row, "total_reasoning_steps", 0) or 0,
                            total_tool_calls=getattr(row, "total_tool_calls", 0) or 0,
                            status_history=getattr(row, "status_history", None) or [],
                        )
                        sm = SessionStateMachine(state)
                        self._sessions[session_id] = sm
                        loaded_count += 1

                # 同步 Checkpoint 版本计数器，避免重启后从 1 开始导致 UNIQUE 冲突
                if self._sessions:
                    session_uuids = [UUID(sid) for sid in self._sessions]
                    version_result = await db_session.execute(
                        select(
                            CheckpointModel.session_id,
                            func.max(CheckpointModel.version).label("max_version"),
                        )
                        .where(CheckpointModel.session_id.in_(session_uuids))
                        .group_by(CheckpointModel.session_id)
                    )
                    for version_row in version_result:
                        sid = str(version_row.session_id)
                        self._checkpoint_mgr.sync_version(sid, version_row.max_version)

                    # 同步事件序号下限，避免重启后新事件与历史事件序号冲突
                    event_result = await db_session.execute(
                        select(
                            EventModel.session_id,
                            func.max(EventModel.sequence).label("max_sequence"),
                        )
                        .where(EventModel.session_id.in_(session_uuids))
                        .group_by(EventModel.session_id)
                    )
                    for event_row in event_result:
                        self._publisher.sync_sequence_floor(
                            str(event_row.session_id), int(event_row.max_sequence or 0)
                        )

                logger.info("从 PG 加载 %d 个活跃 Session", loaded_count)
                return loaded_count

        except Exception as e:
            logger.warning("Session 恢复失败: %s", e, exc_info=True)
            return 0
