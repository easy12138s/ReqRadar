"""P3 Runtime Core 全面单元测试。

覆盖 Session 状态机、EventPublisher、InMemoryEventBus、
CheckpointManager、CheckpointStorage 以及端到端流程。
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from reqradar.cognitive_rt.runtime.checkpoint import (
    CheckpointManager,
    CheckpointRecord,
    StateSummary,
)
from reqradar.cognitive_rt.runtime.checkpoint_storage import (
    CheckpointStorage,
    ColdStateStorage,
    HotStateStorage,
)
from reqradar.cognitive_rt.runtime.event_bus import InMemoryEventBus
from reqradar.cognitive_rt.runtime.events import EventPublisher
from reqradar.cognitive_rt.runtime.runner_factory import create_runner_components
from reqradar.cognitive_rt.runtime.session import (
    IllegalTransitionError,
    SessionStateMachine,
    create_session,
)
from reqradar.kernel.enums import (
    CheckpointType,
    DimensionStatus,
    EventLevel,
    EventType,
    SessionStatus,
)

# ---------------------------------------------------------------------------
# 测试辅助
# ---------------------------------------------------------------------------

SESSION_ID = "test-session-001"
PROJECT_ID = "test-project-001"
USER_ID = "test-user-001"


@pytest.fixture
def state_machine() -> SessionStateMachine:
    """创建一个新的 CREATED 状态机实例。"""
    return create_session(SESSION_ID, PROJECT_ID, USER_ID)


@pytest.fixture
def event_publisher() -> EventPublisher:
    """创建一个新的事件发布器实例。"""
    return EventPublisher()


@pytest.fixture
def event_bus() -> InMemoryEventBus:
    """创建一个新的内存事件总线实例。"""
    return InMemoryEventBus()


@pytest.fixture
def checkpoint_manager() -> CheckpointManager:
    """创建一个新的 Checkpoint 管理器实例。"""
    return CheckpointManager()


@pytest.fixture
def state_summary() -> StateSummary:
    """创建一个测试用状态摘要。"""
    return StateSummary(
        current_step=1,
        total_steps=10,
        evidence_count=3,
        dimension_status={"performance": "in_progress", "security": "not_started"},
        context_usage=500,
        context_budget=4000,
    )


@pytest.fixture
def hot_storage() -> HotStateStorage:
    """创建一个新的热状态存储实例。"""
    return HotStateStorage(max_hot=3)


@pytest.fixture
def cold_storage() -> ColdStateStorage:
    """创建一个新的冷状态存储实例。"""
    return ColdStateStorage()


@pytest.fixture
def checkpoint_storage(
    hot_storage: HotStateStorage,
    cold_storage: ColdStateStorage,
) -> CheckpointStorage:
    """创建一个新的 Checkpoint 存储管理器实例。"""
    return CheckpointStorage(hot_storage=hot_storage, cold_storage=cold_storage)


# ===========================================================================
# TestSessionStateMachine — Session 状态机测试
# ===========================================================================


class TestSessionStateMachine:
    """Session 状态机的单元测试。"""

    def test_initial_state_is_created(self, state_machine: SessionStateMachine) -> None:
        """新建 Session 应处于 CREATED 状态。"""
        assert state_machine.status == SessionStatus.CREATED

    def test_created_to_ready_transition(self, state_machine: SessionStateMachine) -> None:
        """CREATED -> READY 转换应成功。"""
        state_machine.transition(SessionStatus.READY)
        assert state_machine.status == SessionStatus.READY

    def test_ready_to_running_transition(self, state_machine: SessionStateMachine) -> None:
        """READY -> RUNNING 转换应成功，且 started_at 被设置。"""
        state_machine.transition(SessionStatus.READY)
        assert state_machine.state.started_at is None

        state_machine.transition(SessionStatus.RUNNING)
        assert state_machine.status == SessionStatus.RUNNING
        assert state_machine.state.started_at is not None

    def test_running_to_completed_transition(self, state_machine: SessionStateMachine) -> None:
        """RUNNING -> COMPLETED 转换应成功，且 finished_at 被设置。"""
        state_machine.transition(SessionStatus.READY)
        state_machine.transition(SessionStatus.RUNNING)
        state_machine.transition(SessionStatus.COMPLETED)

        assert state_machine.status == SessionStatus.COMPLETED
        assert state_machine.state.finished_at is not None

    def test_invalid_transition_raises_error(self, state_machine: SessionStateMachine) -> None:
        """CREATED -> COMPLETED 是非法转换，应抛出 IllegalTransitionError。"""
        with pytest.raises(IllegalTransitionError) as exc_info:
            state_machine.transition(SessionStatus.COMPLETED)

        assert exc_info.value.current == SessionStatus.CREATED
        assert exc_info.value.target == SessionStatus.COMPLETED

    def test_idempotent_transition(self, state_machine: SessionStateMachine) -> None:
        """RUNNING -> RUNNING 的幂等转换应不报错。"""
        state_machine.transition(SessionStatus.READY)
        state_machine.transition(SessionStatus.RUNNING)

        result = state_machine.transition(SessionStatus.RUNNING)
        assert state_machine.status == SessionStatus.RUNNING
        assert result.status == SessionStatus.RUNNING

    def test_terminal_state_no_transition(self, state_machine: SessionStateMachine) -> None:
        """COMPLETED 是终态，不应再转换到其他状态。"""
        state_machine.transition(SessionStatus.READY)
        state_machine.transition(SessionStatus.RUNNING)
        state_machine.transition(SessionStatus.COMPLETED)

        with pytest.raises(IllegalTransitionError):
            state_machine.transition(SessionStatus.RUNNING)

    def test_status_history_recorded(self, state_machine: SessionStateMachine) -> None:
        """两次转换后，status_history 应有 2 条记录。"""
        state_machine.transition(SessionStatus.READY)
        state_machine.transition(SessionStatus.RUNNING)

        history = state_machine.state.status_history
        assert len(history) == 2

        assert history[0]["from"] == SessionStatus.CREATED.value
        assert history[0]["to"] == SessionStatus.READY.value

        assert history[1]["from"] == SessionStatus.READY.value
        assert history[1]["to"] == SessionStatus.RUNNING.value

    def test_cancel_sets_flag(self, state_machine: SessionStateMachine) -> None:
        """转换到 CANCELLING 应设置 cancel_requested 为 True。"""
        state_machine.transition(SessionStatus.READY)
        state_machine.transition(SessionStatus.RUNNING)
        state_machine.transition(SessionStatus.CANCELLING)

        assert state_machine.state.cancel_requested is True

    def test_error_message_recorded(self, state_machine: SessionStateMachine) -> None:
        """FAILED 转换应记录 error_message 和 error_type。"""
        state_machine.transition(SessionStatus.READY)
        state_machine.transition(SessionStatus.RUNNING)
        state_machine.transition(
            SessionStatus.FAILED,
            error_message="LLM 超时",
            error_type="LLMException",
        )

        assert state_machine.state.error_message == "LLM 超时"
        assert state_machine.state.error_type == "LLMException"

    def test_create_session_factory(self) -> None:
        """create_session() 工厂函数应返回 CREATED 状态的 SessionStateMachine。"""
        session = create_session("s1", "p1", "u1", config={"max_steps": 50})

        assert isinstance(session, SessionStateMachine)
        assert session.status == SessionStatus.CREATED
        assert session.state.session_id == "s1"
        assert session.state.project_id == "p1"
        assert session.state.user_id == "u1"
        assert session.state.config == {"max_steps": 50}


# ===========================================================================
# TestEventPublisher — 事件发布器测试
# ===========================================================================


class TestEventPublisher:
    """事件发布器的单元测试。"""

    def test_publish_creates_event(self, event_publisher: EventPublisher) -> None:
        """publish() 应返回包含正确字段的 EventRecord。"""
        record = event_publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.SESSION_CREATED,
            event_level=EventLevel.SESSION,
            producer="test-producer",
            payload={"key": "value"},
        )

        assert record.session_id == SESSION_ID
        assert record.event_type == EventType.SESSION_CREATED
        assert record.event_level == EventLevel.SESSION
        assert record.producer == "test-producer"
        assert record.payload == {"key": "value"}
        assert record.event_id
        assert record.sequence == 1

    def test_sequence_auto_increment(self, event_publisher: EventPublisher) -> None:
        """第二个事件的 sequence 应为 2。"""
        event_publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.SESSION_CREATED,
            event_level=EventLevel.SESSION,
            producer="test",
        )
        second = event_publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.SESSION_STARTED,
            event_level=EventLevel.SESSION,
            producer="test",
        )

        assert second.sequence == 2

    def test_get_events_by_session(self, event_publisher: EventPublisher) -> None:
        """get_events() 应返回指定 Session 的所有事件。"""
        event_publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.SESSION_CREATED,
            event_level=EventLevel.SESSION,
            producer="test",
        )
        event_publisher.publish(
            session_id="other-session",
            event_type=EventType.SESSION_CREATED,
            event_level=EventLevel.SESSION,
            producer="test",
        )

        events = event_publisher.get_events(SESSION_ID)
        assert len(events) == 1
        assert events[0].session_id == SESSION_ID

    def test_get_events_by_type(self, event_publisher: EventPublisher) -> None:
        """get_events() 后按事件类型过滤应正确。"""
        event_publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.SESSION_CREATED,
            event_level=EventLevel.SESSION,
            producer="test",
        )
        event_publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.STEP_STARTED,
            event_level=EventLevel.REASONING,
            producer="test",
        )
        event_publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.STEP_COMPLETED,
            event_level=EventLevel.REASONING,
            producer="test",
        )

        step_events = [
            event
            for event in event_publisher.get_events(SESSION_ID)
            if event.event_type == EventType.STEP_STARTED
        ]
        assert len(step_events) == 1
        assert step_events[0].event_type == EventType.STEP_STARTED

    def test_clear_session(self, event_publisher: EventPublisher) -> None:
        """clear(session_id) 应仅清除指定 Session 的事件。"""
        event_publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.SESSION_CREATED,
            event_level=EventLevel.SESSION,
            producer="test",
        )
        event_publisher.publish(
            session_id="other-session",
            event_type=EventType.SESSION_CREATED,
            event_level=EventLevel.SESSION,
            producer="test",
        )

        event_publisher.clear(SESSION_ID)

        assert len(event_publisher.get_events(SESSION_ID)) == 0
        assert len(event_publisher.get_events("other-session")) == 1

    def test_publish_to_bus(self) -> None:
        """当提供 bus 时，publish() 应调用 bus.publish()。"""
        mock_bus = MagicMock()
        publisher = EventPublisher(bus=mock_bus)

        record = publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.SESSION_CREATED,
            event_level=EventLevel.SESSION,
            producer="test",
        )

        mock_bus.publish.assert_called_once_with(event_record=record)


# ===========================================================================
# TestInMemoryEventBus — 内存事件总线测试
# ===========================================================================


class TestInMemoryEventBus:
    """内存事件总线的单元测试。"""

    @pytest.mark.asyncio
    async def test_publish_creates_message(self, event_bus: InMemoryEventBus) -> None:
        """publish() 应返回 message_id。"""
        mock_event = MagicMock()
        mock_event.session_id = SESSION_ID
        mock_event.event_id = "evt-001"
        mock_event.event_type = EventType.SESSION_CREATED
        mock_event.sequence = 1
        mock_event.timestamp = "2026-01-01T00:00:00Z"
        mock_event.payload = {}

        msg_id = await event_bus.publish(event_record=mock_event)
        assert msg_id
        assert isinstance(msg_id, str)

    @pytest.mark.asyncio
    async def test_get_messages(self, event_bus: InMemoryEventBus) -> None:
        """get_messages() 应返回已发布的消息。"""
        mock_event = MagicMock()
        mock_event.session_id = SESSION_ID
        mock_event.event_id = "evt-001"
        mock_event.event_type = EventType.SESSION_CREATED
        mock_event.sequence = 1
        mock_event.timestamp = "2026-01-01T00:00:00Z"
        mock_event.payload = {}

        await event_bus.publish(event_record=mock_event)
        channel = f"{SESSION_ID}"
        messages = event_bus.get_messages(channel)

        assert len(messages) == 1
        assert messages[0].channel == channel
        assert messages[0].data["event_id"] == "evt-001"

    @pytest.mark.asyncio
    async def test_max_len_truncation(self) -> None:
        """消息数超过 max_len 时应被截断。"""
        bus = InMemoryEventBus(max_len=3)
        channel = f"{SESSION_ID}"

        for i in range(5):
            mock_event = MagicMock()
            mock_event.session_id = SESSION_ID
            mock_event.event_id = f"evt-{i:03d}"
            mock_event.event_type = EventType.STEP_STARTED
            mock_event.sequence = i + 1
            mock_event.timestamp = "2026-01-01T00:00:00Z"
            mock_event.payload = {}
            await bus.publish(event_record=mock_event)

        messages = bus.get_messages(channel)
        assert len(messages) == 3
        assert messages[0].data["event_id"] == "evt-002"

    @pytest.mark.asyncio
    async def test_redis_mode_does_not_retain_local_channel_messages(self) -> None:
        class _FakeRedis:
            def __init__(self) -> None:
                self.entries: list[tuple[str, dict]] = []

            async def xadd(self, key: str, fields: dict) -> None:
                self.entries.append((key, fields))

        bus = InMemoryEventBus()
        fake_redis = _FakeRedis()
        bus._connected = True
        bus._redis = fake_redis
        mock_event = MagicMock()
        mock_event.session_id = SESSION_ID
        mock_event.event_id = "evt-redis"
        mock_event.event_type = EventType.SESSION_CREATED
        mock_event.sequence = 1
        mock_event.timestamp = "2026-01-01T00:00:00Z"
        mock_event.payload = {}

        await bus.publish(event_record=mock_event)

        assert bus.get_messages(SESSION_ID) == []
        assert len(fake_redis.entries) == 1
        assert fake_redis.entries[0][0] == f"reqradar:events:{SESSION_ID}"

    @pytest.mark.asyncio
    async def test_subscribe_and_notify(self, event_bus: InMemoryEventBus) -> None:
        """订阅者应收到消息通知。"""
        subscriber = MagicMock()
        subscriber.on_message = MagicMock()
        channel = f"{SESSION_ID}"
        event_bus.subscribe(channel, subscriber)

        mock_event = MagicMock()
        mock_event.session_id = SESSION_ID
        mock_event.event_id = "evt-001"
        mock_event.event_type = EventType.SESSION_CREATED
        mock_event.sequence = 1
        mock_event.timestamp = "2026-01-01T00:00:00Z"
        mock_event.payload = {}

        await event_bus.publish(event_record=mock_event)

        subscriber.on_message.assert_called_once()
        received_msg = subscriber.on_message.call_args[0][0]
        assert received_msg.channel == channel


# ===========================================================================
# TestCheckpointManager — Checkpoint 管理器测试
# ===========================================================================


class TestCheckpointManager:
    """Checkpoint 管理器的单元测试。"""

    def test_create_checkpoint(
        self, checkpoint_manager: CheckpointManager, state_summary: StateSummary
    ) -> None:
        """创建的 Checkpoint 应有正确的版本号。"""
        cp = checkpoint_manager.create_checkpoint(
            session_id=SESSION_ID,
            checkpoint_type=CheckpointType.STEP_COMPLETE,
            state_summary=state_summary,
        )

        assert cp.version == 1
        assert cp.session_id == SESSION_ID
        assert cp.type == CheckpointType.STEP_COMPLETE

    def test_version_auto_increment(
        self, checkpoint_manager: CheckpointManager, state_summary: StateSummary
    ) -> None:
        """第二个 Checkpoint 的 version 应为 2。"""
        checkpoint_manager.create_checkpoint(
            session_id=SESSION_ID,
            checkpoint_type=CheckpointType.STEP_COMPLETE,
            state_summary=state_summary,
        )
        cp2 = checkpoint_manager.create_checkpoint(
            session_id=SESSION_ID,
            checkpoint_type=CheckpointType.PERIODIC,
            state_summary=state_summary,
        )

        assert cp2.version == 2

    def test_previous_version_chain(
        self, checkpoint_manager: CheckpointManager, state_summary: StateSummary
    ) -> None:
        """第二个 Checkpoint 的 previous_version 应为 1。"""
        checkpoint_manager.create_checkpoint(
            session_id=SESSION_ID,
            checkpoint_type=CheckpointType.STEP_COMPLETE,
            state_summary=state_summary,
        )
        cp2 = checkpoint_manager.create_checkpoint(
            session_id=SESSION_ID,
            checkpoint_type=CheckpointType.PERIODIC,
            state_summary=state_summary,
        )

        assert cp2.previous_version == 1

    def test_get_latest(
        self, checkpoint_manager: CheckpointManager, state_summary: StateSummary
    ) -> None:
        """get_latest() 应返回最高版本的 Checkpoint。"""
        checkpoint_manager.create_checkpoint(
            session_id=SESSION_ID,
            checkpoint_type=CheckpointType.STEP_COMPLETE,
            state_summary=state_summary,
        )
        checkpoint_manager.create_checkpoint(
            session_id=SESSION_ID,
            checkpoint_type=CheckpointType.PERIODIC,
            state_summary=state_summary,
        )

        latest = checkpoint_manager.get_latest(SESSION_ID)
        assert latest is not None
        assert latest.version == 2

    def test_get_version(
        self, checkpoint_manager: CheckpointManager, state_summary: StateSummary
    ) -> None:
        """get_version() 应返回指定版本的 Checkpoint。"""
        checkpoint_manager.create_checkpoint(
            session_id=SESSION_ID,
            checkpoint_type=CheckpointType.STEP_COMPLETE,
            state_summary=state_summary,
        )
        checkpoint_manager.create_checkpoint(
            session_id=SESSION_ID,
            checkpoint_type=CheckpointType.PERIODIC,
            state_summary=state_summary,
        )

        cp1 = checkpoint_manager.get_version(SESSION_ID, 1)
        assert cp1 is not None
        assert cp1.version == 1

        cp2 = checkpoint_manager.get_version(SESSION_ID, 2)
        assert cp2 is not None
        assert cp2.version == 2

        assert checkpoint_manager.get_version(SESSION_ID, 99) is None

    def test_diff_computation(self, checkpoint_manager: CheckpointManager) -> None:
        """两个 Checkpoint 之间的 diff 应正确追踪维度变化。"""
        summary1 = StateSummary(
            current_step=1,
            total_steps=10,
            dimension_status={"performance": "in_progress", "security": "not_started"},
        )
        summary2 = StateSummary(
            current_step=2,
            total_steps=10,
            dimension_status={
                "performance": "completed",
                "security": "in_progress",
                "usability": "not_started",
            },
        )

        checkpoint_manager.create_checkpoint(
            session_id=SESSION_ID,
            checkpoint_type=CheckpointType.STEP_COMPLETE,
            state_summary=summary1,
        )
        cp2 = checkpoint_manager.create_checkpoint(
            session_id=SESSION_ID,
            checkpoint_type=CheckpointType.PERIODIC,
            state_summary=summary2,
        )

        assert "usability" in cp2.diff["added"]
        assert "performance" in cp2.diff["modified"]
        assert "security" in cp2.diff["modified"]
        assert len(cp2.diff["removed"]) == 0


# ===========================================================================
# TestCheckpointStorage — Checkpoint 存储测试
# ===========================================================================


class TestCheckpointStorage:
    """Checkpoint 存储（热/冷/协调）的单元测试。"""

    def test_hot_storage_save_load(
        self, hot_storage: HotStateStorage, state_summary: StateSummary
    ) -> None:
        """HotStateStorage 的 save/load 应正确工作。"""
        record = CheckpointRecord(
            checkpoint_id="cp-001",
            session_id=SESSION_ID,
            version=1,
            previous_version=None,
            created_at=datetime.now(UTC),
            created_by="test",
            type=CheckpointType.STEP_COMPLETE,
            state_summary=state_summary,
        )
        hot_storage.save(record)

        loaded = hot_storage.load(SESSION_ID)
        assert loaded is not None
        assert loaded["version"] == 1
        assert loaded["checkpoint_id"] == "cp-001"

    def test_hot_storage_max_limit(self) -> None:
        """热状态存储应只保留最近 N 个状态。"""
        storage = HotStateStorage(max_hot=2)

        for i in range(4):
            record = MagicMock()
            record.session_id = SESSION_ID
            record.checkpoint_id = f"cp-{i:03d}"
            record.version = i + 1
            record.state_summary = StateSummary()
            record.hot_state = {}
            record.created_at = "2026-01-01T00:00:00Z"
            storage.save(record)

        states = storage.get_all(SESSION_ID)
        assert len(states) == 2
        assert states[0]["version"] == 3
        assert states[1]["version"] == 4

    def test_hot_storage_bounds_session_count(self) -> None:
        storage = HotStateStorage(max_hot=1, max_sessions=2)
        for session_id in ("s1", "s2", "s3"):
            record = MagicMock()
            record.session_id = session_id
            record.checkpoint_id = f"cp-{session_id}"
            record.version = 1
            record.state_summary = StateSummary()
            record.hot_state = {}
            record.created_at = "2026-01-01T00:00:00Z"
            storage.save(record)
        assert storage.get_all("s1") == []
        assert len(storage.get_all("s2")) == 1
        assert len(storage.get_all("s3")) == 1

    def test_cold_storage_memory_entries_are_bounded(self) -> None:
        storage = ColdStateStorage(max_entries=2)
        for i in range(3):
            record = MagicMock()
            record.checkpoint_id = f"cp-{i}"
            record.session_id = SESSION_ID
            record.version = i + 1
            record.created_at = "2026-01-01T00:00:00Z"
            record.state_summary = {}
            record.hot_state = {}
            storage.save(record)
        assert storage.load("memory://cp-0") is None
        assert storage.load("memory://cp-1") is not None
        assert storage.load("memory://cp-2") is not None

    def test_cold_storage_memory_uri(
        self, cold_storage: ColdStateStorage, state_summary: StateSummary
    ) -> None:
        """无 base_path 的 ColdStateStorage 应使用 memory:// URI。"""
        record = CheckpointRecord(
            checkpoint_id="cp-001",
            session_id=SESSION_ID,
            version=1,
            previous_version=None,
            created_at=datetime.now(UTC),
            created_by="test",
            type=CheckpointType.STEP_COMPLETE,
            state_summary=state_summary,
        )

        uri = cold_storage.save(record)
        assert uri is not None
        assert uri.startswith("memory://")

        loaded = cold_storage.load(uri)
        assert loaded is not None
        assert loaded["checkpoint_id"] == "cp-001"

    def test_cold_storage_file(self, tmp_path) -> None:
        """有 base_path 的 ColdStateStorage 应写入 JSON 文件。"""
        from types import SimpleNamespace

        storage = ColdStateStorage(base_path=tmp_path)

        record = SimpleNamespace(
            checkpoint_id="cp-001",
            session_id=SESSION_ID,
            version=1,
            created_at="2026-01-01T00:00:00Z",
            state_summary={"step": 1},
            hot_state={},
        )

        uri = storage.save(record)
        assert uri is not None

        loaded = storage.load(uri)
        assert loaded is not None
        assert loaded["checkpoint_id"] == "cp-001"

        with open(uri, encoding="utf-8") as f:
            data = json.load(f)
        assert data["session_id"] == SESSION_ID

    def test_checkpoint_storage_coordinates(
        self,
        checkpoint_storage: CheckpointStorage,
        state_summary: StateSummary,
    ) -> None:
        """CheckpointStorage 应同时保存到热区和冷区。"""
        record = CheckpointRecord(
            checkpoint_id="cp-001",
            session_id=SESSION_ID,
            version=1,
            previous_version=None,
            created_at=datetime.now(UTC),
            created_by="test",
            type=CheckpointType.STEP_COMPLETE,
            state_summary=state_summary,
        )

        checkpoint_storage.save(record)

        hot_loaded = checkpoint_storage.load_latest(SESSION_ID)
        assert hot_loaded is not None
        assert hot_loaded["version"] == 1


# ===========================================================================
# TestEndToEndRuntimeFlow — 端到端运行时流程测试
# ===========================================================================


class TestEndToEndRuntimeFlow:
    """端到端运行时流程的集成测试。"""

    def test_full_lifecycle(self) -> None:
        """完整生命周期：CREATE -> READY -> RUNNING -> checkpoint -> COMPLETED。"""
        session = create_session(SESSION_ID, PROJECT_ID, USER_ID)
        publisher = EventPublisher()
        checkpoint_mgr = CheckpointManager()

        assert session.status == SessionStatus.CREATED
        publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.SESSION_CREATED,
            event_level=EventLevel.SESSION,
            producer="runtime",
        )

        session.transition(SessionStatus.READY)
        session.transition(SessionStatus.RUNNING)
        publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.SESSION_STARTED,
            event_level=EventLevel.SESSION,
            producer="runtime",
        )

        summary = StateSummary(
            current_step=5,
            total_steps=10,
            dimension_status={"performance": "completed"},
        )
        cp = checkpoint_mgr.create_checkpoint(
            session_id=SESSION_ID,
            checkpoint_type=CheckpointType.STEP_COMPLETE,
            state_summary=summary,
        )
        assert cp.version == 1

        session.transition(SessionStatus.COMPLETED)
        publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.SESSION_COMPLETED,
            event_level=EventLevel.SESSION,
            producer="runtime",
        )

        assert session.status == SessionStatus.COMPLETED
        assert session.state.finished_at is not None

    def test_cancel_flow(self) -> None:
        """取消流程：RUNNING -> CANCELLING -> CANCELLED。"""
        session = create_session(SESSION_ID, PROJECT_ID, USER_ID)
        publisher = EventPublisher()

        session.transition(SessionStatus.READY)
        session.transition(SessionStatus.RUNNING)

        session.transition(SessionStatus.CANCELLING)
        assert session.state.cancel_requested is True
        publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.SESSION_CANCELLING,
            event_level=EventLevel.SESSION,
            producer="runtime",
        )

        session.transition(SessionStatus.CANCELLED)
        publisher.publish(
            session_id=SESSION_ID,
            event_type=EventType.SESSION_CANCELLED,
            event_level=EventLevel.SESSION,
            producer="runtime",
        )

        assert session.status == SessionStatus.CANCELLED


# ===========================================================================
# TestSharedMockScenario — 共享确定性 Mock 场景自检
# ===========================================================================


class TestSharedMockScenario:
    """验证共享 Mock 场景无状态、可重复，并且两种边界共享同一份数据。"""

    async def test_shared_mock_is_stateless_and_repeatable(self, scripted_llm_client) -> None:
        from httpx import ASGITransport, AsyncClient

        from reqradar.cognitive_rt.cognition.schemas import REPORT_DATA_SCHEMA
        from tests.mock_llm import (
            AUTH_FILE_SENTINEL,
            DEFAULT_REQUIREMENT_TEXT,
            EMBEDDING_DIMENSIONS,
            EXPECTED_REPORT_DATA,
            ScriptedLLMClient,
        )
        from tests.mock_llm import (
            app as mock_app,
        )

        assert DEFAULT_REQUIREMENT_TEXT
        assert AUTH_FILE_SENTINEL
        assert EXPECTED_REPORT_DATA["requirement_title"] == "邮箱登录需求分析"

        step_prompt = (
            f"## 需求\n{DEFAULT_REQUIREMENT_TEXT}\n\n## 当前进度\n步骤 1/10\n累计证据：0 条"
        )
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "读取文件",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ]

        for client in (scripted_llm_client, ScriptedLLMClient()):
            assert await client.supports_tool_calling() is True
            first = await client.complete_with_tools(
                [{"role": "user", "content": step_prompt}], tools
            )
            second = await client.complete_with_tools(
                [{"role": "user", "content": step_prompt}], tools
            )
            for response in (first, second):
                assert len(response["tool_calls"]) == 1
                tool_call = response["tool_calls"][0]
                assert tool_call["name"] == "read_file"
                assert "auth.py" in tool_call["arguments"]
                assert response["assistant_message"]["tool_calls"]
                assert isinstance(response["tokens"], int)

        report = await scripted_llm_client.complete_structured(
            [{"role": "user", "content": "请生成结构化分析报告"}],
            REPORT_DATA_SCHEMA,
        )
        assert report == EXPECTED_REPORT_DATA

        transport = ASGITransport(app=mock_app)
        async with AsyncClient(transport=transport, base_url="http://mock") as http:
            health = await http.get("/health")
            assert health.status_code == 200

            embeddings = await http.post(
                "/v1/embeddings", json={"input": ["alpha", "beta"], "model": "mock"}
            )
            assert embeddings.status_code == 200
            data = embeddings.json()["data"]
            assert len(data) == 2
            assert len(data[0]["embedding"]) == EMBEDDING_DIMENSIONS
            repeat = await http.post("/v1/embeddings", json={"input": ["alpha"], "model": "mock"})
            assert repeat.json()["data"][0]["embedding"] == data[0]["embedding"]

            calls = await http.get("/__mock__/calls")
            assert calls.json()["total"] >= 1
            assert any(call["kind"] == "embeddings" for call in calls.json()["calls"])

            reset = await http.post("/__mock__/reset")
            assert reset.json()["total"] == 0
            assert (await http.get("/__mock__/calls")).json()["calls"] == []


# ===========================================================================
# TestRunnerFactory — Runner 工厂依赖注入
# ===========================================================================


class TestRunnerFactory:
    async def test_runner_factory_injects_client_and_read_permissions(
        self, tmp_path, scripted_llm_client
    ) -> None:
        from tests.mock_llm import AUTH_FILE_SENTINEL, DEFAULT_REQUIREMENT_TEXT

        (tmp_path / "auth.py").write_text(
            f'def login():\n    return "{AUTH_FILE_SENTINEL}"\n',
            encoding="utf-8",
        )

        agent, client, registry = create_runner_components(
            session_id=SESSION_ID,
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
            project_id=PROJECT_ID,
            user_id=USER_ID,
            config={"depth": "quick"},
            repo_path=str(tmp_path),
            llm_client=scripted_llm_client,
        )

        assert client is scripted_llm_client
        assert agent.user_id == USER_ID
        result = await registry.execute_with_permissions("read_file", path="auth.py")
        assert result.success is True, result.error
        assert AUTH_FILE_SENTINEL in result.data
        assert "Permission denied" not in result.error


# ===========================================================================
# TestReactRunner — 真实 ReAct Runner 工具/证据/Checkpoint
# ===========================================================================


class TestReactRunner:
    async def test_await_with_heartbeat_publishes_waiting_event(self, monkeypatch) -> None:
        from reqradar.cognitive_rt.cognition import runner as runner_module

        publisher = EventPublisher()

        async def slow_call():
            await asyncio.sleep(0.06)
            return {"ok": True}

        monkeypatch.setattr(runner_module, "_HEARTBEAT_INTERVAL_SECONDS", 0.02)
        result = await runner_module._await_with_heartbeat(
            slow_call(),
            event_publisher=publisher,
            session_id="heartbeat-session",
            step=2,
            phase="正在生成分析报告",
        )

        assert result == {"ok": True}
        events = publisher.get_events("heartbeat-session")
        heartbeats = [
            event
            for event in events
            if event.event_type == EventType.CONTEXT_COLLECTED
            and event.payload.get("heartbeat") is True
        ]
        assert heartbeats
        assert "正在生成分析报告" in heartbeats[0].payload["summary"]
        assert "第 2 步" in heartbeats[0].payload["summary"]

    async def test_last_step_forces_structured_assessment_for_evidence(self, tmp_path) -> None:
        from reqradar.cognitive_rt.cognition.runner import run_react_analysis
        from tests.mock_llm import EXPECTED_REPORT_DATA, STEP_3_STEP_DATA

        (tmp_path / "auth.py").write_text(
            "def login():\n    return True\n", encoding="utf-8"
        )

        class ToolLoopLLM:
            _api_key = "test"

            def __init__(self) -> None:
                self.tool_calls = 0
                self.step_assessments = 0

            async def supports_tool_calling(self) -> bool:
                return True

            async def complete_with_tools(self, messages, tools, **kwargs):
                self.tool_calls += 1
                call = {
                    "id": f"call-{self.tool_calls}",
                    "name": "read_file",
                    "arguments": json.dumps({"path": "auth.py"}),
                }
                return {
                    "content": None,
                    "tool_calls": [call],
                    "assistant_message": {"role": "assistant", "content": None},
                    "tokens": 10,
                }

            async def complete_structured(self, messages, schema, **kwargs):
                if schema.get("name") == "step_assessment":
                    self.step_assessments += 1
                    return json.loads(json.dumps(STEP_3_STEP_DATA, ensure_ascii=False))
                return json.loads(json.dumps(EXPECTED_REPORT_DATA, ensure_ascii=False))

            async def complete(self, messages, **kwargs):
                return json.dumps(EXPECTED_REPORT_DATA, ensure_ascii=False)

            def estimate_tokens(self, messages) -> int:
                return 10

        session_id = "runner-forced-assessment"
        publisher = EventPublisher()
        llm = ToolLoopLLM()
        agent, client, registry = create_runner_components(
            session_id=session_id,
            requirement_text="分析 auth.py",
            project_id=PROJECT_ID,
            user_id=USER_ID,
            config={"depth": "quick"},
            repo_path=str(tmp_path),
            llm_client=llm,
        )
        agent.max_steps = 2

        report = await run_react_analysis(
            agent=agent,
            llm_client=client,
            tool_registry=registry,
            config={"depth": "quick"},
            requirement_text="分析 auth.py",
            session_id=session_id,
            event_publisher=publisher,
            checkpoint_interval=0,
        )

        assert report == EXPECTED_REPORT_DATA
        assert llm.tool_calls == 1
        assert llm.step_assessments == 1
        assert agent.step_count == 2
        assert agent.evidence_collector.evidences
        assert agent.dimension_tracker.status_summary()["understanding"] == "sufficient"
        events = publisher.get_events(session_id)
        assert any(event.event_type == EventType.EVIDENCE_ADDED for event in events)
        dim_events = [
            event for event in events if event.event_type == EventType.DIMENSION_CHANGED
        ]
        assert dim_events
        assert dim_events[-1].payload["understanding"] == "sufficient"

    async def test_react_runner_emits_real_tool_evidence_and_checkpoint(
        self, tmp_path, scripted_llm_client
    ) -> None:
        from reqradar.cognitive_rt.cognition.runner import run_react_analysis
        from tests.mock_llm import (
            AUTH_FILE_SENTINEL,
            DEFAULT_REQUIREMENT_TEXT,
            EXPECTED_REPORT_DATA,
        )

        (tmp_path / "auth.py").write_text(
            "def login(email, password):\n"
            f'    """{AUTH_FILE_SENTINEL}"""\n'
            "    return email == 'user@example.com'\n",
            encoding="utf-8",
        )

        publisher = EventPublisher()
        manager = CheckpointManager(storage=CheckpointStorage())
        agent, client, registry = create_runner_components(
            session_id="runner-session-001",
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
            project_id=PROJECT_ID,
            user_id=USER_ID,
            config={"depth": "quick"},
            repo_path=str(tmp_path),
            llm_client=scripted_llm_client,
        )

        report_data = await run_react_analysis(
            agent=agent,
            llm_client=client,
            tool_registry=registry,
            config={"depth": "quick"},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
            session_id="runner-session-001",
            event_publisher=publisher,
            checkpoint_mgr=manager,
            checkpoint_interval=3,
        )

        assert agent.step_count == 3
        assert len(agent.tool_call_history) == 1
        assert report_data == EXPECTED_REPORT_DATA

        events = publisher.get_events("runner-session-001")
        tool_returned = [event for event in events if event.event_type == EventType.TOOL_RETURNED]
        assert tool_returned, "缺少 TOOL_RETURNED 事件"
        successful = [event for event in tool_returned if event.payload["success"]]
        assert len(successful) == 1
        assert successful[0].payload["tool"] == "read_file"
        assert successful[0].payload["arguments"] == {"path": "auth.py"}
        assert AUTH_FILE_SENTINEL in successful[0].payload["result_preview"]

        evidence_events = [
            event for event in events if event.event_type == EventType.EVIDENCE_ADDED
        ]
        assert evidence_events
        assert all("evidence_count" not in event.payload for event in evidence_events)
        assert any(
            "auth.py" in event.payload["content"]
            and event.payload["evidence_id"].startswith("ev-")
            and event.payload["source_uri"]
            for event in evidence_events
        )

        dimension_events = [
            event for event in events if event.event_type == EventType.DIMENSION_CHANGED
        ]
        assert dimension_events
        final_dimensions = dimension_events[-1].payload
        assert set(final_dimensions) == {
            "understanding",
            "impact",
            "risk",
            "change",
            "decision",
            "evidence",
            "verification",
        }
        assert all(status == DimensionStatus.SUFFICIENT for status in final_dimensions.values())

        latest = manager.get_latest("runner-session-001")
        assert latest is not None
        assert latest.type == CheckpointType.STEP_COMPLETE
        assert latest.version >= 1

    async def test_tool_call_steps_emit_step_completed_and_checkpoint(
        self, tmp_path, scripted_llm_client
    ) -> None:
        """工具调用步骤也必须发布 STEP_COMPLETED 并按间隔落检查点。"""
        from reqradar.cognitive_rt.cognition.runner import run_react_analysis
        from tests.mock_llm import AUTH_FILE_SENTINEL, DEFAULT_REQUIREMENT_TEXT

        (tmp_path / "auth.py").write_text(
            "def login(email, password):\n"
            f'    """{AUTH_FILE_SENTINEL}"""\n'
            "    return email == 'user@example.com'\n",
            encoding="utf-8",
        )

        session_id = "runner-checkpoint-every-step"
        publisher = EventPublisher()
        manager = CheckpointManager(storage=CheckpointStorage())
        agent, client, registry = create_runner_components(
            session_id=session_id,
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
            project_id=PROJECT_ID,
            user_id=USER_ID,
            config={"depth": "quick"},
            repo_path=str(tmp_path),
            llm_client=scripted_llm_client,
        )

        await run_react_analysis(
            agent=agent,
            llm_client=client,
            tool_registry=registry,
            config={"depth": "quick"},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
            session_id=session_id,
            event_publisher=publisher,
            checkpoint_mgr=manager,
            checkpoint_interval=1,
        )

        events = publisher.get_events(session_id)
        completed_steps = [
            event.payload["step"]
            for event in events
            if event.event_type == EventType.STEP_COMPLETED
        ]
        assert completed_steps == [1, 2, 3]
        latest = manager.get_latest(session_id)
        assert latest is not None
        assert latest.version == 3, "每步都应创建检查点（包括第 1 步工具调用步骤）"

    async def test_read_file_failure_cannot_emit_successful_tool_result(
        self, tmp_path, scripted_llm_client
    ) -> None:
        from reqradar.cognitive_rt.cognition.runner import run_react_analysis
        from tests.mock_llm import AUTH_FILE_SENTINEL, DEFAULT_REQUIREMENT_TEXT

        publisher = EventPublisher()
        agent, client, registry = create_runner_components(
            session_id="runner-failure-001",
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
            project_id=PROJECT_ID,
            user_id=USER_ID,
            config={"depth": "quick"},
            repo_path=str(tmp_path),
            llm_client=scripted_llm_client,
        )

        await run_react_analysis(
            agent=agent,
            llm_client=client,
            tool_registry=registry,
            config={"depth": "quick"},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
            session_id="runner-failure-001",
            event_publisher=publisher,
            checkpoint_interval=0,
        )

        events = publisher.get_events("runner-failure-001")
        tool_returned = [event for event in events if event.event_type == EventType.TOOL_RETURNED]
        assert tool_returned
        assert all(event.payload["success"] is False for event in tool_returned)
        assert all("File not found" in event.payload["error"] for event in tool_returned)
        assert not any(
            event.payload["success"] and AUTH_FILE_SENTINEL in event.payload["result_preview"]
            for event in tool_returned
        )


# ===========================================================================
# TestSessionPersistence — 完成持久化、drain 与历史查询
# ===========================================================================


def _make_persistent_service(runtime_pg):
    from reqradar.cognitive_rt.runtime.checkpoint_storage import CheckpointStorage
    from reqradar.cognitive_rt.runtime.session_api import SessionService

    factory = runtime_pg["async_factory"]
    publisher = EventPublisher(db_session_factory=factory)
    storage = CheckpointStorage(db_session_factory=factory)
    manager = CheckpointManager(storage=storage)
    return SessionService(
        event_publisher=publisher,
        checkpoint_manager=manager,
        checkpoint_storage=storage,
        db_session_factory=factory,
        sync_db_session_factory=runtime_pg["sync_factory"],
    )


def _make_completed_agent():
    from reqradar.cognitive_rt.cognition.analysis_agent import AnalysisAgent
    from reqradar.cognitive_rt.cognition.dimension import DEFAULT_DIMENSIONS
    from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT

    agent = AnalysisAgent(
        requirement_text=DEFAULT_REQUIREMENT_TEXT,
        project_id=PROJECT_ID,
        user_id=USER_ID,
        depth="quick",
    )
    agent.step_count = 3
    agent.tool_call_history.append(
        {
            "step": 1,
            "tool": "read_file",
            "parameters": {"path": "auth.py"},
            "result_summary": "auth.py content",
        }
    )
    agent.record_evidence(
        type="code",
        source="auth.py",
        content="auth.py 中的 login 流程需要加入邮箱登录校验与连续失败次数限制",
        confidence="high",
        dimensions=["impact", "evidence"],
    )
    for dimension in DEFAULT_DIMENSIONS:
        agent.dimension_tracker.mark_sufficient(dimension)
    return agent


class TestSessionPersistence:
    async def test_finalize_is_idempotent_across_sessions(self, runtime_pg, seed_project) -> None:
        from uuid import NAMESPACE_URL, UUID, uuid5

        from sqlalchemy import select

        from reqradar.kernel.models import CognitiveSession, DimensionResult, EvidenceRecord
        from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT, EXPECTED_REPORT_DATA

        factory = runtime_pg["async_factory"]
        service = _make_persistent_service(runtime_pg)
        project_id = await seed_project(factory)
        sessions = []

        for _ in range(2):
            info = await service.create(
                project_id=project_id,
                user_id=USER_ID,
                config={"depth": "quick"},
                requirement_text=DEFAULT_REQUIREMENT_TEXT,
            )
            agent = _make_completed_agent()
            await service._finalize_completed_session(info.session_id, agent, EXPECTED_REPORT_DATA)
            await service._finalize_completed_session(info.session_id, agent, EXPECTED_REPORT_DATA)
            sessions.append(info.session_id)

        async with factory() as db:
            total_evidence = 0
            for session_id in sessions:
                evidence_rows = (
                    (
                        await db.execute(
                            select(EvidenceRecord).where(
                                EvidenceRecord.session_id == UUID(session_id)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(evidence_rows) == 1
                total_evidence += len(evidence_rows)
                assert evidence_rows[0].id == uuid5(NAMESPACE_URL, f"{session_id}:ev-001").hex
                assert evidence_rows[0].detail["original_evidence_id"] == "ev-001"
                assert evidence_rows[0].detail["full_content"]
                assert len(evidence_rows[0].content) <= 200

                dimension_rows = (
                    (
                        await db.execute(
                            select(DimensionResult).where(
                                DimensionResult.session_id == UUID(session_id)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(dimension_rows) == 7
                assert {row.dimension_id for row in dimension_rows} == {
                    "understanding",
                    "impact",
                    "risk",
                    "change",
                    "decision",
                    "evidence",
                    "verification",
                }
                assert all(row.status == "sufficient" for row in dimension_rows)

                session_row = (
                    await db.execute(
                        select(CognitiveSession).where(
                            CognitiveSession.session_id == UUID(session_id)
                        )
                    )
                ).scalar_one()
                assert session_row.status == SessionStatus.COMPLETED.value
                assert session_row.total_reasoning_steps == 3
                assert session_row.total_tool_calls == 1
                assert session_row.finished_at is not None
                assert session_row.state["final_report_data"] == EXPECTED_REPORT_DATA
            assert total_evidence == 2

        await service._publisher.drain()

    async def test_completed_session_history_comes_from_pg_and_filters_project(
        self, runtime_pg, seed_project
    ) -> None:
        from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT, EXPECTED_REPORT_DATA

        factory = runtime_pg["async_factory"]
        service = _make_persistent_service(runtime_pg)
        project_a = await seed_project(factory, name="history-a")
        project_b = await seed_project(factory, name="history-b")

        completed = {}
        for project_id in (project_a, project_b):
            info = await service.create(
                project_id=project_id,
                user_id=USER_ID,
                config={"depth": "quick"},
                requirement_text=DEFAULT_REQUIREMENT_TEXT,
            )
            await service._finalize_completed_session(
                info.session_id, _make_completed_agent(), EXPECTED_REPORT_DATA
            )
            completed[project_id] = info.session_id

        await service._publisher.drain()
        service._sessions.clear()

        sessions_a = await service.list_sessions(project_id=project_a)
        assert [session.session_id for session in sessions_a] == [completed[project_a]]
        assert sessions_a[0].status == SessionStatus.COMPLETED
        assert sessions_a[0].requirement_text == DEFAULT_REQUIREMENT_TEXT
        assert sessions_a[0].config["depth"] == "quick"
        assert sessions_a[0].report_data == EXPECTED_REPORT_DATA

        sessions_b = await service.list_sessions(project_id=project_b)
        assert [session.session_id for session in sessions_b] == [completed[project_b]]

        completed_sessions = await service.list_sessions(status=SessionStatus.COMPLETED, limit=1)
        assert len(completed_sessions) == 1
        assert completed_sessions[0].status == SessionStatus.COMPLETED

    async def test_pg_rehydrate_restores_config_state_and_counters(
        self, runtime_pg, seed_project
    ) -> None:

        from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT, EXPECTED_REPORT_DATA

        factory = runtime_pg["async_factory"]
        service = _make_persistent_service(runtime_pg)
        project_id = await seed_project(factory, name="rehydrate")
        info = await service.create(
            project_id=project_id,
            user_id=USER_ID,
            config={"depth": "deep", "label": "keep"},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
        )
        sm = await service._get(info.session_id)
        sm.transition(SessionStatus.RUNNING)
        sm.state.last_checkpoint_version = 2
        await service._finalize_completed_session(
            info.session_id, _make_completed_agent(), EXPECTED_REPORT_DATA
        )
        await service._publisher.drain()
        service._sessions.clear()

        restored = await service.get(info.session_id)
        assert restored.status == SessionStatus.COMPLETED
        assert restored.requirement_text == DEFAULT_REQUIREMENT_TEXT
        assert restored.config == {
            "depth": "deep",
            "label": "keep",
            "requirement_text": DEFAULT_REQUIREMENT_TEXT,
        }
        assert restored.report_data == EXPECTED_REPORT_DATA
        assert restored.total_reasoning_steps == 3
        assert restored.total_tool_calls == 1
        assert restored.last_checkpoint_version == 2
        assert restored.error_message is None
        assert restored.started_at is not None
        assert restored.finished_at is not None

    async def test_drain_failure_prevents_session_completed(
        self, runtime_pg, seed_project, tmp_path, scripted_llm_client, monkeypatch
    ) -> None:
        import asyncio
        import contextlib
        from uuid import UUID

        from sqlalchemy import select

        from reqradar.kernel.models import CognitiveSession
        from tests.mock_llm import AUTH_FILE_SENTINEL, DEFAULT_REQUIREMENT_TEXT

        factory = runtime_pg["async_factory"]
        service = _make_persistent_service(runtime_pg)
        project_id = await seed_project(factory, name="drain-failure")
        info = await service.create(
            project_id=project_id,
            user_id=USER_ID,
            config={"depth": "quick"},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
        )
        await service._publisher.drain()

        (tmp_path / "auth.py").write_text(AUTH_FILE_SENTINEL, encoding="utf-8")
        agent, client, registry = create_runner_components(
            session_id=info.session_id,
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
            project_id=project_id,
            user_id=USER_ID,
            config={"depth": "quick"},
            repo_path=str(tmp_path),
            llm_client=scripted_llm_client,
        )

        async def failing_persist(record):
            raise RuntimeError("event persistence failed")

        monkeypatch.setattr(service._publisher, "_persist_to_pg", failing_persist)

        await service.start(
            info.session_id,
            agent=agent,
            llm_client=client,
            tool_registry=registry,
            config={"depth": "quick"},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
        )
        await asyncio.gather(*list(service._background_tasks))
        with contextlib.suppress(RuntimeError):
            await service._publisher.drain()

        # PG 持久化持续失败时保留内存事件供重试，避免丢事件；失败路径不应写入 SESSION_COMPLETED
        memory_types = [event.event_type for event in service._publisher.get_events(info.session_id)]
        assert EventType.SESSION_FAILED in memory_types
        assert EventType.SESSION_COMPLETED not in memory_types
        assert service._publisher._pending_tasks.get(info.session_id)
        persisted_events = await service.load_events_from_pg(info.session_id, limit=0)
        assert all(evt["event_type"] != EventType.SESSION_COMPLETED.value for evt in persisted_events)

        async with factory() as db:
            row = (
                await db.execute(
                    select(CognitiveSession).where(
                        CognitiveSession.session_id == UUID(info.session_id)
                    )
                )
            ).scalar_one()
            assert row.status == SessionStatus.FAILED.value
            failed_transitions = [entry for entry in row.status_history if entry["to"] == "FAILED"]
            assert len(failed_transitions) == 1

    async def test_checkpoint_pg_preserves_type_and_drains(self, runtime_pg, seed_project) -> None:
        from uuid import UUID

        from sqlalchemy import select

        from reqradar.kernel.models import Checkpoint as CheckpointModel
        from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT

        factory = runtime_pg["async_factory"]
        service = _make_persistent_service(runtime_pg)
        project_id = await seed_project(factory, name="checkpoint")
        info = await service.create(
            project_id=project_id,
            user_id=USER_ID,
            config={"depth": "quick"},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
        )
        await service._publisher.drain()

        record = service._checkpoint_mgr.create_checkpoint(
            session_id=info.session_id,
            checkpoint_type=CheckpointType.STEP_COMPLETE,
            state_summary=StateSummary(
                current_step=3,
                evidence_count=1,
                dimension_status={"impact": DimensionStatus.SUFFICIENT},
            ),
        )
        await service._checkpoint_storage.drain()

        async with factory() as db:
            row = (
                await db.execute(
                    select(CheckpointModel).where(
                        CheckpointModel.session_id == UUID(info.session_id)
                    )
                )
            ).scalar_one()
            assert row.type == "STEP_COMPLETE"
            assert row.version == record.version
            assert row.state_summary["dimension_status"]["impact"] == "sufficient"

        from reqradar.cognitive_rt.runtime.checkpoint_storage import CheckpointStorage

        broken_storage = CheckpointStorage(db_session_factory=factory)
        broken_manager = CheckpointManager(storage=broken_storage)
        broken_manager.create_checkpoint(
            session_id="not-a-uuid",
            checkpoint_type=CheckpointType.STEP_COMPLETE,
            state_summary=StateSummary(),
        )
        with pytest.raises(ValueError):
            await broken_storage.drain()

    async def test_manual_checkpoint_is_queryable_immediately_without_drain(
        self, runtime_pg, seed_project
    ) -> None:
        from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT

        factory = runtime_pg["async_factory"]
        service = _make_persistent_service(runtime_pg)
        project_id = await seed_project(factory, name="checkpoint-immediate")
        info = await service.create(
            project_id=project_id,
            user_id=USER_ID,
            config={"depth": "quick"},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
        )

        checkpoint_id = await service.checkpoint(info.session_id)

        listed = await service.list_checkpoints(info.session_id)
        assert listed["total"] == 1
        detail = await service.get_checkpoint(info.session_id, listed["items"][0]["version"])
        assert detail["checkpoint_id"] == checkpoint_id

    async def test_restart_restores_event_sequence_after_checkpoint_restore(
        self, runtime_pg, seed_project
    ) -> None:
        from uuid import UUID

        from sqlalchemy import func, select

        from reqradar.kernel.models import Event as EventModel
        from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT

        factory = runtime_pg["async_factory"]
        first = _make_persistent_service(runtime_pg)
        project_id = await seed_project(factory, name="event-seq-restore")
        info = await first.create(
            project_id=project_id,
            user_id=USER_ID,
            config={"depth": "quick"},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
        )
        await first._publisher.drain(info.session_id)
        await first.checkpoint(info.session_id)
        await first._publisher.drain(info.session_id)
        await first._checkpoint_storage.drain(info.session_id)

        async with factory() as db:
            old_max = (
                await db.execute(
                    select(func.max(EventModel.sequence)).where(
                        EventModel.session_id == UUID(info.session_id)
                    )
                )
            ).scalar_one()
            old_count = (
                await db.execute(
                    select(func.count())
                    .select_from(EventModel)
                    .where(EventModel.session_id == UUID(info.session_id))
                )
            ).scalar_one()
        assert old_max == 2

        # 模拟服务重启：新进程/新 EventPublisher 处理同一历史 Session
        second = _make_persistent_service(runtime_pg)
        restored = await second.restore_checkpoint(info.session_id, 1)
        assert restored["status"] == "READY"
        await second._publisher.drain(info.session_id)

        async with factory() as db:
            new_max = (
                await db.execute(
                    select(func.max(EventModel.sequence)).where(
                        EventModel.session_id == UUID(info.session_id)
                    )
                )
            ).scalar_one()
            new_count = (
                await db.execute(
                    select(func.count())
                    .select_from(EventModel)
                    .where(EventModel.session_id == UUID(info.session_id))
                )
            ).scalar_one()
        assert new_max == old_max + 1
        assert new_count == old_count + 1

        second._publisher.publish(
            session_id=info.session_id,
            event_type=EventType.SESSION_STARTED,
            event_level=EventLevel.SESSION,
            producer="session_service",
        )
        await second._publisher.drain(info.session_id)
        async with factory() as db:
            final_max = (
                await db.execute(
                    select(func.max(EventModel.sequence)).where(
                        EventModel.session_id == UUID(info.session_id)
                    )
                )
            ).scalar_one()
        assert final_max == new_max + 1

    async def test_load_active_sessions_syncs_event_sequence(
        self, runtime_pg, seed_project
    ) -> None:
        import asyncio
        from uuid import UUID

        from sqlalchemy import func, select

        from reqradar.kernel.models import Event as EventModel
        from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT

        factory = runtime_pg["async_factory"]
        first = _make_persistent_service(runtime_pg)
        project_id = await seed_project(factory, name="event-seq-active")
        info = await first.create(
            project_id=project_id,
            user_id=USER_ID,
            config={"depth": "quick"},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
        )
        await first._publisher.drain(info.session_id)
        sm = await first._get(info.session_id)
        sm.transition(SessionStatus.RUNNING)
        await asyncio.to_thread(
            first._update_pg_status_sync, info.session_id, SessionStatus.RUNNING, sm.state
        )
        async with factory() as db:
            old_max = (
                await db.execute(
                    select(func.max(EventModel.sequence)).where(
                        EventModel.session_id == UUID(info.session_id)
                    )
                )
            ).scalar_one()
        assert old_max == 1

        second = _make_persistent_service(runtime_pg)
        assert await second.load_active_sessions() >= 1
        second._publisher.publish(
            session_id=info.session_id,
            event_type=EventType.SESSION_STARTED,
            event_level=EventLevel.SESSION,
            producer="session_service",
        )
        await second._publisher.drain(info.session_id)
        async with factory() as db:
            new_max = (
                await db.execute(
                    select(func.max(EventModel.sequence)).where(
                        EventModel.session_id == UUID(info.session_id)
                    )
                )
            ).scalar_one()
        assert new_max == old_max + 1


# ===========================================================================
# TestReviewRegressions — 取消竞态、配置覆盖、按 Session drain、环境隔离
# ===========================================================================


def test_embedding_environment_is_fully_isolated() -> None:
    import os

    from tests import conftest

    expected = {
        "EMBEDDING__API_KEY",
        "EMBEDDING__API_BASE",
        "EMBEDDING__MODEL",
        "EMBEDDING__DIMENSIONS",
        "REQRADAR_EMBEDDING__API_KEY",
        "REQRADAR_EMBEDDING__API_BASE",
        "REQRADAR_EMBEDDING__MODEL",
        "REQRADAR_EMBEDDING__DIMENSIONS",
    }
    assert expected <= set(conftest.REAL_LLM_ENV_VARS)
    assert all(os.environ.get(key) is None for key in conftest.REAL_LLM_ENV_VARS)


class TestReviewRegressions:
    async def test_cancel_during_analysis_keeps_cancelled_and_no_report(
        self, runtime_pg, seed_project, tmp_path
    ) -> None:
        import asyncio
        from uuid import UUID

        from sqlalchemy import select

        from reqradar.kernel.models import CognitiveSession
        from tests.mock_llm import (
            AUTH_FILE_SENTINEL,
            DEFAULT_REQUIREMENT_TEXT,
            ScriptedLLMClient,
        )

        class BlockingScriptedClient(ScriptedLLMClient):
            def __init__(self) -> None:
                super().__init__()
                self.started = asyncio.Event()
                self.release = asyncio.Event()
                self._blocked = False

            async def complete_with_tools(self, messages, tools, **kwargs):
                if not self._blocked:
                    self._blocked = True
                    self.started.set()
                    await self.release.wait()
                return await super().complete_with_tools(messages, tools, **kwargs)

        factory = runtime_pg["async_factory"]
        service = _make_persistent_service(runtime_pg)
        project_id = await seed_project(factory, name="cancel-race")
        info = await service.create(
            project_id=project_id,
            user_id=USER_ID,
            config={"depth": "quick"},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
        )
        await service._publisher.drain()

        (tmp_path / "auth.py").write_text(AUTH_FILE_SENTINEL, encoding="utf-8")
        client = BlockingScriptedClient()
        agent, _, registry = create_runner_components(
            session_id=info.session_id,
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
            project_id=project_id,
            user_id=USER_ID,
            config={"depth": "quick"},
            repo_path=str(tmp_path),
            llm_client=client,
        )

        await service.start(
            info.session_id,
            agent=agent,
            llm_client=client,
            tool_registry=registry,
            config={"depth": "quick"},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
        )

        await asyncio.wait_for(client.started.wait(), timeout=5)
        cancelled = await service.cancel(info.session_id)
        assert cancelled.status == SessionStatus.CANCELLED

        client.release.set()
        await asyncio.gather(*list(service._background_tasks))
        await service._publisher.drain()

        async with factory() as db:
            row = (
                await db.execute(
                    select(CognitiveSession).where(
                        CognitiveSession.session_id == UUID(info.session_id)
                    )
                )
            ).scalar_one()
            assert row.status == SessionStatus.CANCELLED.value
            assert "final_report_data" not in (row.state or {})

        assert service._publisher.get_events(info.session_id) == []
        assert info.session_id not in service._sessions
        persisted_events = await service.load_events_from_pg(info.session_id, limit=0)
        event_types = [evt["event_type"] for evt in persisted_events]
        assert EventType.SESSION_CANCELLED.value in event_types
        assert EventType.SESSION_COMPLETED.value not in event_types

    async def test_cancel_between_completion_check_and_commit_keeps_cancelled(
        self, runtime_pg, seed_project, monkeypatch
    ) -> None:
        from uuid import UUID

        from sqlalchemy import select

        from reqradar.kernel.models import (
            CognitiveSession,
            DimensionResult,
            EvidenceRecord,
        )
        from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT, EXPECTED_REPORT_DATA

        factory = runtime_pg["async_factory"]
        service = _make_persistent_service(runtime_pg)
        project_id = await seed_project(factory, name="commit-interleave")
        info = await service.create(
            project_id=project_id,
            user_id=USER_ID,
            config={"depth": "quick"},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
        )
        sm = await service._get(info.session_id)
        sm.transition(SessionStatus.RUNNING)
        await service._publisher.drain()

        original_commit = service._commit_completion
        interleaved = False

        async def cancel_before_completion_commit(session_id, prepared):
            nonlocal interleaved
            interleaved = True
            await service.cancel(session_id)
            return await original_commit(session_id, prepared)

        monkeypatch.setattr(service, "_commit_completion", cancel_before_completion_commit)

        finalized = await service._finalize_completed_session(
            info.session_id, _make_completed_agent(), EXPECTED_REPORT_DATA
        )
        assert interleaved is True
        assert finalized is False

        async with factory() as db:
            row = (
                await db.execute(
                    select(CognitiveSession).where(
                        CognitiveSession.session_id == UUID(info.session_id)
                    )
                )
            ).scalar_one()
            assert row.status == SessionStatus.CANCELLED.value
            assert "final_report_data" not in (row.state or {})

            evidence_rows = (
                (
                    await db.execute(
                        select(EvidenceRecord).where(
                            EvidenceRecord.session_id == UUID(info.session_id)
                        )
                    )
                )
                .scalars()
                .all()
            )
            dimension_rows = (
                (
                    await db.execute(
                        select(DimensionResult).where(
                            DimensionResult.session_id == UUID(info.session_id)
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert evidence_rows == []
            assert dimension_rows == []

        await service._publisher.drain()

    async def test_start_requirement_override_updates_response_and_pg(
        self, runtime_pg, seed_project, scripted_llm_client, monkeypatch
    ) -> None:
        import asyncio

        from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT, EXPECTED_REPORT_DATA

        factory = runtime_pg["async_factory"]
        service = _make_persistent_service(runtime_pg)
        project_id = await seed_project(factory, name="override-requirement")
        info = await service.create(
            project_id=project_id,
            user_id=USER_ID,
            config={"depth": "quick"},
            requirement_text="old requirement",
        )
        await service._publisher.drain()

        async def noop_run_analysis(**kwargs):
            return None

        monkeypatch.setattr(service, "_run_analysis", noop_run_analysis)

        started = await service.start(
            info.session_id,
            agent=object(),
            llm_client=scripted_llm_client,
            tool_registry=object(),
            config={"depth": "deep"},
            requirement_text="new requirement",
        )
        assert started.requirement_text == "new requirement"
        assert started.config["requirement_text"] == "new requirement"
        assert started.config["depth"] == "deep"

        await asyncio.gather(*list(service._background_tasks))
        await service._finalize_completed_session(
            info.session_id, _make_completed_agent(), EXPECTED_REPORT_DATA
        )
        await service._publisher.drain()
        service._sessions.clear()

        restored = await service.get(info.session_id)
        assert restored.requirement_text == "new requirement"
        assert restored.config["requirement_text"] == "new requirement"
        assert restored.config["depth"] == "deep"
        assert DEFAULT_REQUIREMENT_TEXT

    async def test_drain_errors_are_scoped_to_session(
        self, runtime_pg, seed_project, monkeypatch
    ) -> None:
        from uuid import UUID

        from sqlalchemy import select

        from reqradar.kernel.models import Event as EventModel
        from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT

        factory = runtime_pg["async_factory"]
        service = _make_persistent_service(runtime_pg)
        project_id = await seed_project(factory, name="drain-scope")
        session_a = await service.create(
            project_id=project_id,
            user_id=USER_ID,
            config={},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
        )
        session_b = await service.create(
            project_id=project_id,
            user_id=USER_ID,
            config={},
            requirement_text=DEFAULT_REQUIREMENT_TEXT,
        )
        publisher = service._publisher
        await publisher.drain()

        original_persist = publisher._persist_to_pg

        async def flaky_persist(record):
            if record.session_id == session_a.session_id:
                raise RuntimeError("session A persistence failed")
            return await original_persist(record)

        monkeypatch.setattr(publisher, "_persist_to_pg", flaky_persist)

        publisher.publish(
            session_id=session_a.session_id,
            event_type=EventType.SESSION_CHECKPOINTED,
            event_level=EventLevel.SESSION,
            producer="test",
            payload={"which": "a"},
        )
        publisher.publish(
            session_id=session_b.session_id,
            event_type=EventType.SESSION_CHECKPOINTED,
            event_level=EventLevel.SESSION,
            producer="test",
            payload={"which": "b"},
        )

        with pytest.raises(RuntimeError, match="session A persistence failed"):
            await publisher.drain(session_a.session_id)

        await publisher.drain(session_b.session_id)

        async with factory() as db:
            rows = (
                (
                    await db.execute(
                        select(EventModel).where(
                            EventModel.session_id == UUID(session_b.session_id)
                        )
                    )
                )
                .scalars()
                .all()
            )
        assert any(row.payload.get("which") == "b" for row in rows)
