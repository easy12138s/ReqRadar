"""Session 生命周期服务 — 创建、启动、取消、查询 Session。"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4

from reqradar.cognitive_rt.runtime.checkpoint import CheckpointManager, StateSummary
from reqradar.cognitive_rt.runtime.checkpoint_storage import CheckpointStorage
from reqradar.cognitive_rt.runtime.events import EventPublisher
from reqradar.cognitive_rt.runtime.session import (
    IllegalTransitionError,
    SessionStateMachine,
    create_session,
)
from reqradar.kernel.enums import (
    CheckpointType,
    EventLevel,
    EventType,
    SessionStatus,
)

logger = logging.getLogger(__name__)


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
        self._sessions: dict[str, SessionStateMachine] = {}
        self._background_tasks: set[asyncio.Task] = set()

    def set_db_session_factory(self, factory: object) -> None:
        """设置异步数据库会话工厂。"""
        self._db_session_factory = factory

    def set_llm_client(self, llm_client: object) -> None:
        """设置 LLM 客户端引用（用于 create 阶段预检 LLM 是否配置）。"""
        self._llm_client = llm_client

    def set_sync_db_session_factory(self, factory: object) -> None:
        """设置同步数据库会话工厂（用于线程池中执行的同步 PG 查询）。"""
        self._sync_db_session_factory = factory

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
                raise LLMError("LLM_API_KEY 未配置，无法创建分析任务。请在设置页面配置 LLM 后重试。")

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
        sm.state.config = merged_config
        effective_requirement = (
            requirement_text
            if requirement_text is not None
            else str(merged_config.get("requirement_text", "") or "")
        )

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
        await asyncio.to_thread(self._update_pg_status_sync, session_id, SessionStatus.CANCELLED)

        # 从内存缓存移除（已持久化到 PG）
        self._sessions.pop(session_id, None)

        return self._to_info(sm)

    async def complete(self, session_id: str) -> SessionInfo:
        """完成 Session。

        Args:
            session_id: Session ID

        Returns:
            Session 信息
        """
        sm = await self._get(session_id)
        sm.transition(SessionStatus.COMPLETED)

        self._publisher.publish(
            session_id=session_id,
            event_type=EventType.SESSION_COMPLETED,
            event_level=EventLevel.SESSION,
            producer="session_service",
        )

        logger.info("Session 完成: %s", session_id)

        # 更新 PG 状态（在线程池中执行同步 DB 操作，避免阻塞事件循环）
        await asyncio.to_thread(self._update_pg_status_sync, session_id, SessionStatus.COMPLETED)

        # 从内存缓存移除（已持久化到 PG）
        self._sessions.pop(session_id, None)

        return self._to_info(sm)

    async def fail(self, session_id: str, error_message: str, error_type: str = "unknown") -> SessionInfo:
        """标记 Session 失败。

        Args:
            session_id: Session ID
            error_message: 错误信息
            error_type: 错误类型

        Returns:
            Session 信息
        """
        sm = await self._get(session_id)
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
        await asyncio.to_thread(self._update_pg_status_sync, session_id, SessionStatus.FAILED)

        # 从内存缓存移除（已持久化到 PG）
        self._sessions.pop(session_id, None)

        return self._to_info(sm)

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

        record = self._checkpoint_mgr.create_checkpoint(
            session_id=session_id,
            checkpoint_type=checkpoint_type,
            state_summary=summary,
        )
        # create_checkpoint 内部已通过 self._storage.save() 持久化
        # 此处不再重复调用 save() 以避免双写导致 PG UNIQUE 冲突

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

    def list_sessions(self, status: SessionStatus | None = None) -> list[SessionInfo]:
        """列出所有 Session。"""
        result = []
        for sm in self._sessions.values():
            if status is None or sm.status == status:
                result.append(self._to_info(sm))
        return result

    def get_events(self, session_id: str) -> list:
        """获取 Session 的事件列表。"""
        return self._publisher.get_events(session_id)

    async def get_evidence(
        self,
        session_id: str,
        evidence_type: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        """获取 Session 的证据列表。

        从 EventPublisher 的事件历史中提取 EVIDENCE_ADDED 事件。
        """
        await self._get(session_id)
        events = self._publisher.get_events(session_id)
        evidence = []
        for evt in events:
            if evt.event_type == "EVIDENCE_ADDED":
                payload = evt.payload or {}
                if evidence_type and payload.get("evidence_type") != evidence_type:
                    continue
                evidence.append(payload)
        return evidence[-limit:]

    async def get_dimensions(self, session_id: str) -> dict:
        """获取 Session 的维度状态。

        从最新的 CHECKPOINTED 事件中提取维度状态。
        """
        sm = await self._get(session_id)
        events = self._publisher.get_events(session_id)
        for evt in reversed(events):
            payload = evt.payload or {}
            if "dimension_status" in payload:
                return payload["dimension_status"]
        if sm.state.last_checkpoint_version > 0:
            return {"status": "available", "version": sm.state.last_checkpoint_version}
        return {"status": "no_data"}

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
            await run_react_analysis(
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
                on_complete=self._on_analysis_complete,
                on_fail=self._on_analysis_fail,
                on_checkpoint=self._on_analysis_checkpoint,
            )
        except Exception as e:
            logger.error("Runner 执行异常: %s", e)
            try:
                await self.fail(session_id, str(e))
            except Exception as e:
                logger.error("Session fail 转换也失败: session=%s", session_id, exc_info=True)

    async def _on_analysis_complete(self, session_id: str) -> None:
        """Runner 完成回调。"""
        try:
            sm = await self._get(session_id)
            # 若 Session 已处于终态（CANCELLED/FAILED），不再转换
            if sm.status in (SessionStatus.CANCELLED, SessionStatus.FAILED):
                logger.info("Session 已处于终态 %s，跳过 complete 转换: %s", sm.status.value, session_id)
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
                    self._sessions[session_id] = sm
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
                result = db_session.execute(
                    select(CognitiveSession).where(
                        CognitiveSession.session_id == session_id
                    )
                )
                row = result.scalar_one_or_none()

                if row:
                    state = RuntimeState(
                        session_id=str(row.session_id),
                        project_id=str(row.project_id) if row.project_id else "",
                        user_id=str(row.user_id) if row.user_id else "",
                        status=SessionStatus(row.status),
                        created_at=row.created_at or datetime.now(UTC),
                        updated_at=getattr(row, 'updated_at', None) or datetime.now(UTC),
                        started_at=getattr(row, 'started_at', None),
                        finished_at=getattr(row, 'finished_at', None),
                        config=getattr(row, 'config', None) or {},
                        state=getattr(row, 'state', None) or {},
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

    def _query_project_repo_path_sync(self, project_id: str) -> str | None:
        """同步查询 Project.repo_path（由 asyncio.to_thread 调度）。"""
        try:
            from sqlalchemy import select

            from reqradar.kernel.models import Project

            with self._sync_db_session_factory() as db_session:
                result = db_session.execute(
                    select(Project.repo_path).where(Project.id == project_id)
                )
                row = result.one_or_none()
                return row[0] if row else None
        except Exception as e:
            logger.debug("PG 查询 Project.repo_path 失败: %s", e)
            return None

    def _update_pg_status_sync(self, session_id: str, status: SessionStatus) -> None:
        """同步更新 PG 中的 Session 状态（终态转换时调用，由 asyncio.to_thread 调度）。"""
        if not self._sync_db_session_factory:
            return
        try:
            from sqlalchemy import update

            from reqradar.kernel.models import CognitiveSession

            # 复用注入的同步会话工厂，避免每次更新都新建 engine
            with self._sync_db_session_factory() as db_session:
                now = datetime.now(UTC)
                values: dict = {"status": status.value, "updated_at": now}
                if status == SessionStatus.COMPLETED:
                    values["finished_at"] = now
                db_session.execute(
                    update(CognitiveSession)
                    .where(CognitiveSession.session_id == session_id)
                    .values(**values)
                )
                db_session.commit()
                logger.debug("PG 状态更新成功: session=%s, status=%s", session_id, status.value)
        except Exception as e:
            logger.warning("PG 状态更新失败: session=%s, error=%s", session_id, e)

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

            # project_id/user_id 可能不是合法 UUID，安全转换
            def _safe_uuid(val: str | None) -> UUID | None:
                if not val:
                    return None
                try:
                    return UUID(val)
                except ValueError:
                    return None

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

            # 查询非终态的 Session
            terminal_statuses = {
                SessionStatus.COMPLETED.value,
                SessionStatus.FAILED.value,
                SessionStatus.CANCELLED.value,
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
                        ).where(
                            CheckpointModel.session_id.in_(session_uuids)
                        ).group_by(CheckpointModel.session_id)
                    )
                    for version_row in version_result:
                        sid = str(version_row.session_id)
                        self._checkpoint_mgr.sync_version(sid, version_row.max_version)

                logger.info("从 PG 加载 %d 个活跃 Session", loaded_count)
                return loaded_count

        except Exception as e:
            logger.warning("Session 恢复失败: %s", e, exc_info=True)
            return 0
