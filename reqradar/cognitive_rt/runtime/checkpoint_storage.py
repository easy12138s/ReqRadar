"""Checkpoint 存储分区 — 热/冷/可重建三区策略。"""

from __future__ import annotations

import asyncio
import json
import logging
from enum import Enum
from pathlib import Path
from uuid import UUID

logger = logging.getLogger(__name__)


class HotStateStorage:
    """热状态存储 — PG JSONB 模拟（内存字典）。"""

    def __init__(self, max_hot: int = 3, max_sessions: int = 1000) -> None:
        """初始化热状态存储。

        Args:
            max_hot: 每个 Session 保留的热状态数量
            max_sessions: 内存中最多保留的 Session 数量
        """
        self._max_hot = max_hot
        self._max_sessions = max(1, int(max_sessions))
        self._hot_states: dict[str, list[dict]] = {}  # session_id -> list of states

    def save(self, checkpoint_record: object) -> None:
        """保存热状态。"""
        session_id = getattr(checkpoint_record, "session_id", "")
        state = {
            "checkpoint_id": getattr(checkpoint_record, "checkpoint_id", ""),
            "version": getattr(checkpoint_record, "version", 0),
            "state_summary": _serialize(getattr(checkpoint_record, "state_summary", {})),
            "hot_state": getattr(checkpoint_record, "hot_state", {}),
            "created_at": str(getattr(checkpoint_record, "created_at", "")),
        }

        states = self._hot_states.pop(session_id, None)
        if states is None:
            if len(self._hot_states) >= self._max_sessions:
                oldest = next(iter(self._hot_states))
                self._hot_states.pop(oldest, None)
            states = []
        states.append(state)

        # 保留最近 N 个
        if len(states) > self._max_hot:
            states = states[-self._max_hot :]
        self._hot_states[session_id] = states

    def load(self, session_id: str, version: int | None = None) -> dict | None:
        """加载热状态。"""
        states = self._hot_states.get(session_id, [])
        if not states:
            return None
        if version is not None:
            for s in states:
                if s["version"] == version:
                    return s
            return None
        return states[-1]

    def get_all(self, session_id: str) -> list[dict]:
        """获取所有热状态。"""
        return list(self._hot_states.get(session_id, []))


class ColdStateStorage:
    """冷状态存储 — MinIO 模拟（本地文件系统）。"""

    def __init__(self, base_path: str | Path | None = None, max_entries: int = 256) -> None:
        """初始化冷状态存储。

        Args:
            base_path: 冷状态存储根目录
            max_entries: 无文件存储时内存中最多保留的状态数
        """
        self._base_path = Path(base_path) if base_path else None
        self._max_entries = max(1, int(max_entries))
        self._cold_states: dict[str, dict] = {}  # checkpoint_id -> state

    def save(self, checkpoint_record: object) -> str | None:
        """保存冷状态，返回 URI。"""
        checkpoint_id = getattr(checkpoint_record, "checkpoint_id", "")
        session_id = getattr(checkpoint_record, "session_id", "")
        state = {
            "checkpoint_id": checkpoint_id,
            "session_id": session_id,
            "version": getattr(checkpoint_record, "version", 0),
            "full_state": _serialize(checkpoint_record),
            "created_at": str(getattr(checkpoint_record, "created_at", "")),
        }

        # 写入本地文件（有文件存储时不再占用进程内存）
        if self._base_path:
            session_dir = self._base_path / session_id
            session_dir.mkdir(parents=True, exist_ok=True)
            file_path = session_dir / f"{checkpoint_id}.json"
            file_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            return str(file_path)

        self._cold_states.pop(checkpoint_id, None)
        if len(self._cold_states) >= self._max_entries:
            oldest = next(iter(self._cold_states))
            self._cold_states.pop(oldest, None)
        self._cold_states[checkpoint_id] = state
        return f"memory://{checkpoint_id}"

    def load(self, uri: str) -> dict | None:
        """从 URI 加载冷状态。"""
        if uri.startswith("memory://"):
            cp_id = uri.replace("memory://", "")
            return self._cold_states.get(cp_id)

        path = Path(uri)
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        return None


class CheckpointStorage:
    """Checkpoint 存储管理器 — 三区策略协调。"""

    def __init__(
        self,
        hot_storage: HotStateStorage | None = None,
        cold_storage: ColdStateStorage | None = None,
        archive_days: int = 30,
        delete_days: int = 90,
        db_session_factory: object | None = None,
    ) -> None:
        """初始化存储管理器。

        Args:
            hot_storage: 热状态存储
            cold_storage: 冷状态存储
            archive_days: 归档天数
            delete_days: 删除天数
            db_session_factory: 可选的数据库会话工厂（PG 持久化）
        """
        self.hot = hot_storage or HotStateStorage()
        self.cold = cold_storage or ColdStateStorage()
        self._archive_days = archive_days
        self._delete_days = delete_days
        self._db_session_factory = db_session_factory
        self._pending_tasks: dict[str, set[asyncio.Task]] = {}

    def set_db_session_factory(self, factory: object) -> None:
        """设置数据库会话工厂。"""
        self._db_session_factory = factory

    def save(self, checkpoint_record: object) -> None:
        """保存 Checkpoint 到热区和冷区。"""
        self.hot.save(checkpoint_record)
        uri = self.cold.save(checkpoint_record)
        logger.debug("Checkpoint 存储: hot + cold (uri=%s)", uri)

        if self._db_session_factory:
            try:
                loop = asyncio.get_running_loop()
                task = loop.create_task(self._persist_to_pg(checkpoint_record))
                record_session_id = str(getattr(checkpoint_record, "session_id", ""))
                pending = self._pending_tasks.setdefault(record_session_id, set())
                pending.add(task)

                def _done(done_task: asyncio.Task) -> None:
                    if done_task.cancelled():
                        pending.discard(done_task)
                    elif done_task.exception() is None:
                        pending.discard(done_task)
                    if not pending and self._pending_tasks.get(record_session_id) is pending:
                        self._pending_tasks.pop(record_session_id, None)

                task.add_done_callback(_done)
            except RuntimeError:
                logger.debug("无运行事件循环，跳过 Checkpoint PG 持久化")

    async def _persist_to_pg(self, checkpoint_record: object) -> None:
        """将 Checkpoint 持久化到 PostgreSQL；失败记录后重新抛出。"""
        try:
            from reqradar.kernel.models import Checkpoint as CheckpointModel

            session_id = getattr(checkpoint_record, "session_id", "")
            state_summary = _serialize(getattr(checkpoint_record, "state_summary", {}))
            hot_state = getattr(checkpoint_record, "hot_state", {})
            cp_type = getattr(checkpoint_record, "type", None)
            if cp_type is None:
                # 兼容旧记录对象上可能存在的 checkpoint_type 字段
                cp_type = getattr(checkpoint_record, "checkpoint_type", None)
            type_str = (
                cp_type.value if hasattr(cp_type, "value") else str(cp_type or "step_complete")
            )
            async with self._db_session_factory() as db_session:
                db_session.add(
                    CheckpointModel(
                        checkpoint_id=UUID(str(getattr(checkpoint_record, "checkpoint_id", ""))),
                        session_id=UUID(session_id),
                        version=getattr(checkpoint_record, "version", 0),
                        previous_version=getattr(checkpoint_record, "previous_version", None),
                        created_by=getattr(checkpoint_record, "created_by", "cognitive-rt"),
                        type=type_str,
                        state_summary=_json_safe(state_summary),
                        diff=_json_safe(getattr(checkpoint_record, "diff", {}) or {}),
                        hot_state=_json_safe(hot_state),
                        wiki_revision=int(getattr(checkpoint_record, "wiki_revision", 0) or 0),
                        full_state_uri=getattr(checkpoint_record, "full_state_uri", None),
                        metadata_=_json_safe(getattr(checkpoint_record, "metadata", {}) or {}),
                    )
                )
                await db_session.commit()
        except Exception as e:
            logger.warning("Checkpoint PG 持久化失败: %s", e, exc_info=True)
            raise

    async def drain(self, session_id: str | None = None) -> None:
        """等待关键 Checkpoint 持久化任务；只传播指定 Session 的首个异常。"""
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

    def load_latest(self, session_id: str) -> dict | None:
        """加载最新的热状态。"""
        return self.hot.load(session_id)


def _serialize(obj: object) -> dict | str:
    """序列化对象为字典。"""
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "__dict__"):
        return {k: v for k, v in obj.__dict__.items() if not k.startswith("_")}
    return str(obj)


def _json_safe(value: object) -> object:
    """递归转换 Enum / 元组，确保 JSON 列可序列化。"""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_json_safe(item) for item in value]
    return value
