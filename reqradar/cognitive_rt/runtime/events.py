"""Event Stream 发布器 — 结构化推理链事件管理。"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4

from reqradar.kernel.enums import EventLevel, EventType

logger = logging.getLogger(__name__)


@dataclass
class EventRecord:
    """事件记录。"""

    event_id: str
    session_id: str
    sequence: int
    event_type: EventType
    event_level: EventLevel
    timestamp: datetime
    producer: str
    payload: dict = field(default_factory=dict)


class EventPublisher:
    """事件发布器 — 发布事件到内存存储和可选的外部总线。"""

    def __init__(
        self,
        bus: object | None = None,
        db_session_factory: object | None = None,
        max_events_per_session: int = 1000,
    ) -> None:
        """初始化事件发布器。

        Args:
            bus: 可选的事件总线（实现 publish 方法）
            db_session_factory: 可选的数据库会话工厂（PG 持久化）
            max_events_per_session: 每个 Session 最大事件数（防止内存无限增长）
        """
        self._bus = bus
        self._db_session_factory = db_session_factory
        self._max_events_per_session = max_events_per_session
        self._events: dict[str, list[EventRecord]] = {}  # session_id -> events
        self._sequences: dict[str, int] = {}  # session_id -> next sequence
        self._pending_tasks: dict[str, set[asyncio.Task]] = {}
        self._bus_tasks: set[asyncio.Task] = set()

    def set_bus(self, bus: object) -> None:
        """设置事件总线。"""
        self._bus = bus

    def set_db_session_factory(self, factory: object) -> None:
        """设置数据库会话工厂。"""
        self._db_session_factory = factory

    def sync_sequence_floor(self, session_id: str, max_sequence: int) -> None:
        """将 Session 事件序号下限提升到已持久化的最大序号。"""
        if max_sequence > self._sequences.get(session_id, 0):
            self._sequences[session_id] = int(max_sequence)

    async def ensure_session_sequence(self, session_id: str) -> int:
        """从 PG 同步 Session 已持久化的最大事件序号。

        服务重启或从检查点恢复已存在 Session 时，内存序号计数器会从 0 开始；
        若不先对齐，新事件会与历史事件触发 (session_id, sequence) 唯一约束冲突。
        """
        current = self._sequences.get(session_id, 0)
        if not self._db_session_factory:
            return current
        try:
            session_uuid = UUID(session_id)
        except (ValueError, TypeError, AttributeError):
            return current
        try:
            from sqlalchemy import func, select

            from reqradar.kernel.models import Event as EventModel

            async with self._db_session_factory() as db_session:
                db_max = (
                    await db_session.execute(
                        select(func.max(EventModel.sequence)).where(
                            EventModel.session_id == session_uuid
                        )
                    )
                ).scalar()
        except Exception as e:
            logger.warning("同步事件序号失败: session=%s error=%s", session_id, e)
            return self._sequences.get(session_id, 0)
        self.sync_sequence_floor(session_id, int(db_max or 0))
        return self._sequences.get(session_id, 0)

    def publish(
        self,
        session_id: str,
        event_type: EventType,
        event_level: EventLevel,
        producer: str,
        payload: dict | None = None,
    ) -> EventRecord:
        """发布一个事件。

        Args:
            session_id: Session ID
            event_type: 事件类型
            event_level: 事件层级
            producer: 事件生产者
            payload: 事件负载

        Returns:
            创建的事件记录
        """
        seq = self._sequences.get(session_id, 0) + 1
        self._sequences[session_id] = seq

        record = EventRecord(
            event_id=str(uuid4()),
            session_id=session_id,
            sequence=seq,
            event_type=event_type,
            event_level=event_level,
            timestamp=datetime.now(UTC),
            producer=producer,
            payload=payload or {},
        )

        if session_id not in self._events:
            self._events[session_id] = []
        self._events[session_id].append(record)

        # 驱逐旧事件，防止内存无限增长
        if len(self._events[session_id]) > self._max_events_per_session:
            self._events[session_id] = self._events[session_id][-self._max_events_per_session :]

        # 推送到外部总线（兼容同步/异步 bus）
        if self._bus is not None:
            try:
                result = self._bus.publish(event_record=record)
                if asyncio.iscoroutine(result):
                    loop = asyncio.get_running_loop()
                    task = loop.create_task(result)
                    self._bus_tasks.add(task)

                    def _bus_done(done_task: asyncio.Task) -> None:
                        self._bus_tasks.discard(done_task)
                        if not done_task.cancelled() and done_task.exception() is not None:
                            logger.warning("事件总线异步推送失败: %s", done_task.exception())

                    task.add_done_callback(_bus_done)
            except Exception as e:
                logger.warning("事件总线推送失败: %s", e)

        if self._db_session_factory:
            try:
                loop = asyncio.get_running_loop()
                task = loop.create_task(self._persist_to_pg(record))
                self._track_persist_task(task, session_id)
            except RuntimeError:
                logger.debug("无运行事件循环，跳过 PG 持久化")

        logger.debug(
            "事件发布: session=%s, type=%s, level=%s, seq=%s",
            session_id,
            event_type.value,
            event_level.value,
            seq,
        )
        return record

    def _track_persist_task(self, task: asyncio.Task, session_id: str) -> None:
        """按 Session 跟踪关键持久化任务；成功任务完成后移除，失败保留给 drain 抛出。"""
        pending = self._pending_tasks.setdefault(session_id, set())
        pending.add(task)

        def _done(done_task: asyncio.Task) -> None:
            if done_task.cancelled():
                pending.discard(done_task)
            elif done_task.exception() is None:
                pending.discard(done_task)
            if not pending and self._pending_tasks.get(session_id) is pending:
                self._pending_tasks.pop(session_id, None)

        task.add_done_callback(_done)

    async def _persist_to_pg(self, record: EventRecord) -> None:
        """将事件持久化到 PostgreSQL；失败记录后重新抛出。"""
        try:
            async with self._db_session_factory() as db_session:
                from reqradar.kernel.models import Event as EventModel

                db_session.add(
                    EventModel(
                        event_id=UUID(record.event_id),
                        session_id=UUID(record.session_id),
                        sequence=record.sequence,
                        event_type=record.event_type.value,
                        event_level=record.event_level.value,
                        timestamp=record.timestamp,
                        producer=record.producer,
                        payload=record.payload,
                    )
                )
                await db_session.commit()
        except Exception as e:
            logger.warning("事件 PG 持久化失败: %s", e, exc_info=True)
            raise

    async def drain(self, session_id: str | None = None) -> None:
        """等待关键事件持久化任务；只传播指定 Session 的首个异常。"""
        session_ids = [session_id] if session_id is not None else list(self._pending_tasks)

        errors: list[BaseException] = []
        for current_session in session_ids:
            pending = list(self._pending_tasks.get(current_session, set()))
            if not pending:
                continue
            results = await asyncio.gather(*pending, return_exceptions=True)
            errors.extend(result for result in results if isinstance(result, BaseException))
            if not self._pending_tasks.get(current_session):
                self._pending_tasks.pop(current_session, None)

        if errors:
            raise errors[0]

    def get_events(self, session_id: str) -> list[EventRecord]:
        """获取指定 Session 的所有事件。"""
        return list(self._events.get(session_id, []))

    def clear(self, session_id: str | None = None, *, clear_sequences: bool = True) -> None:
        """清除事件记录；clear_sequences=False 时保留序号防止仍在运行的 Runner 碰撞。"""
        if session_id:
            self._events.pop(session_id, None)
            if clear_sequences:
                self._sequences.pop(session_id, None)
        else:
            self._events.clear()
            if clear_sequences:
                self._sequences.clear()
