"""MCP 审计日志 — 工具调用记录与敏感信息脱敏。"""

from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

MCP_TOOL_CALLS: Any = None
MCP_TOOL_DURATION: Any = None
try:  # 可选指标
    from prometheus_client import Counter, Histogram

    MCP_TOOL_CALLS = Counter(
        "reqradar_mcp_tool_calls_total",
        "MCP 工具调用次数",
        ["tool", "status"],
    )
    MCP_TOOL_DURATION = Histogram(
        "reqradar_mcp_tool_duration_seconds",
        "MCP 工具调用耗时（秒）",
        ["tool"],
        buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
    )
except Exception:  # pragma: no cover
    pass

_SENSITIVE_KEYWORDS = frozenset(
    {
        "token",
        "password",
        "secret",
        "api_key",
        "apikey",
        "authorization",
        "credential",
        "private_key",
    }
)

_REDACTED = "***REDACTED***"


def sanitize_arguments(args: dict) -> dict:
    """递归脱敏字典中的敏感字段。"""
    result: dict = {}
    for k, v in args.items():
        if any(kw in k.lower() for kw in _SENSITIVE_KEYWORDS):
            result[k] = _REDACTED
        elif isinstance(v, dict):
            result[k] = sanitize_arguments(v)
        elif isinstance(v, list):
            result[k] = [sanitize_arguments(i) if isinstance(i, dict) else i for i in v]
        else:
            result[k] = v
    return result


@dataclass
class AuditEntry:
    """单条审计日志。"""

    entry_id: str
    tool_name: str
    sanitized_arguments: dict
    result_summary: str
    duration_ms: int
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    key_id: str = ""
    key_name: str = ""
    request_id: str = ""
    success: bool = True
    error: str = ""


class AuditLog:
    """MCP 审计日志（内存模式，P3 后迁移到 PG）。"""

    def __init__(self, max_entries: int = 10000, retention_hours: int = 72) -> None:
        self._entries: list[AuditEntry] = []
        self._max_entries = max_entries
        self._retention_hours = retention_hours
        self._db_session_factory: Any = None
        self._write_queue: queue.Queue[AuditEntry | None] = queue.Queue()
        self._writer_thread: threading.Thread | None = None

    def set_session_factory(self, factory):
        self._db_session_factory = factory
        if factory is not None and (
            self._writer_thread is None or not self._writer_thread.is_alive()
        ):
            self._writer_thread = threading.Thread(
                target=self._writer_loop,
                name="mcp-audit-writer",
                daemon=True,
            )
            self._writer_thread.start()

    def _writer_loop(self) -> None:
        while True:
            entry = self._write_queue.get()
            try:
                if entry is None:
                    return
                self._persist_entry(entry)
            finally:
                self._write_queue.task_done()

    def flush(self, timeout: float = 5.0) -> None:
        """等待队列中审计写库完成（查询/清理前保持一致性）。"""
        if not self._db_session_factory:
            return
        deadline = datetime.now(UTC).timestamp() + max(0.0, timeout)
        while self._write_queue.unfinished_tasks > 0:
            if datetime.now(UTC).timestamp() >= deadline:
                break
            threading.Event().wait(0.01)

    def close(self) -> None:
        thread = self._writer_thread
        if thread is not None and thread.is_alive():
            self._write_queue.put(None)
            thread.join(timeout=2.0)
        self._writer_thread = None

    def _persist_entry(self, entry: AuditEntry) -> None:
        if not self._db_session_factory:
            return
        session = None
        try:
            from reqradar.kernel.models import MCPAccessKey, MCPToolCall

            session = self._db_session_factory()
            access_key_db_id = None
            if entry.key_id:
                ak_db = session.query(MCPAccessKey).filter_by(key_id=entry.key_id).first()
                if ak_db is not None:
                    access_key_db_id = ak_db.id
            session.add(
                MCPToolCall(
                    access_key_id=access_key_db_id,
                    tool_name=entry.tool_name,
                    request_id=entry.request_id or None,
                    arguments_json=entry.sanitized_arguments,
                    result_summary=entry.result_summary[:500],
                    duration_ms=entry.duration_ms,
                    success=entry.success,
                    error_message=entry.error[:500] if entry.error else None,
                )
            )
            session.commit()
        except Exception as e:
            logger.warning("MCP audit PG 持久化失败: %s", e)
        finally:
            if session:
                session.close()

    def clear(self) -> None:
        self._entries.clear()

    def record(
        self,
        tool_name: str,
        arguments: dict,
        result_summary: str,
        duration_ms: int,
        key_id: str = "",
        key_name: str = "",
        request_id: str = "",
        success: bool = True,
        error: str = "",
    ) -> AuditEntry:
        """记录一次工具调用。"""
        import secrets

        entry = AuditEntry(
            entry_id=secrets.token_hex(8),
            tool_name=tool_name,
            sanitized_arguments=sanitize_arguments(arguments),
            result_summary=result_summary,
            duration_ms=duration_ms,
            key_id=key_id,
            key_name=key_name,
            request_id=request_id,
            success=success,
            error=error,
        )
        self._entries.append(entry)
        if len(self._entries) > self._max_entries:
            self._entries = self._entries[-self._max_entries :]
        if MCP_TOOL_CALLS is not None:
            try:
                MCP_TOOL_CALLS.labels(
                    tool=tool_name, status="success" if success else "error"
                ).inc()
            except Exception:  # noqa: BLE001
                pass
        if MCP_TOOL_DURATION is not None:
            try:
                MCP_TOOL_DURATION.labels(tool=tool_name).observe(max(0.0, duration_ms / 1000.0))
            except Exception:  # noqa: BLE001
                pass
        # PG 持久化：异步入队由后台线程批量/顺序写库，避免阻塞 MCP 异步事件循环
        if self._db_session_factory:
            self._write_queue.put(entry)
        logger.info("审计记录: tool=%s, duration=%dms", tool_name, duration_ms)
        return entry

    def query(
        self,
        tool_name: str | None = None,
        key_id: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        """查询审计日志。

        优先从 PG 读取（含 MCPAccessKey LEFT JOIN 获取 key_name），
        PG 不可用时回退到内存模式。
        """
        if self._db_session_factory:
            self.flush()
            return self._query_from_pg(tool_name, key_id, limit)
        return self._query_from_memory(tool_name, key_id, limit)

    def _query_from_pg(
        self,
        tool_name: str | None,
        key_id: str | None,
        limit: int,
    ) -> list[dict]:
        """从 PG 查询审计日志（按 created_at 倒序）。"""
        session = None
        try:
            from sqlalchemy import select

            from reqradar.kernel.models import MCPAccessKey, MCPToolCall

            session = self._db_session_factory()
            stmt = (
                select(
                    MCPToolCall.id,
                    MCPToolCall.tool_name,
                    MCPToolCall.request_id,
                    MCPToolCall.arguments_json,
                    MCPToolCall.result_summary,
                    MCPToolCall.duration_ms,
                    MCPToolCall.success,
                    MCPToolCall.error_message,
                    MCPToolCall.created_at,
                    MCPAccessKey.key_id.label("ak_key_id"),
                    MCPAccessKey.name.label("ak_name"),
                )
                .outerjoin(MCPAccessKey, MCPToolCall.access_key_id == MCPAccessKey.id)
                .order_by(MCPToolCall.created_at.desc())
                .limit(limit)
            )
            if tool_name is not None:
                stmt = stmt.where(MCPToolCall.tool_name == tool_name)
            if key_id is not None:
                stmt = stmt.where(MCPAccessKey.key_id == key_id)

            result = session.execute(stmt)
            rows = result.all()
            return [
                {
                    "entry_id": str(row.id),
                    "tool_name": row.tool_name,
                    "sanitized_arguments": row.arguments_json or {},
                    "result_summary": row.result_summary,
                    "duration_ms": row.duration_ms,
                    "success": bool(row.success),
                    "error_message": row.error_message,
                    "timestamp": row.created_at.isoformat() if row.created_at else "",
                    "key_id": row.ak_key_id or "",
                    "key_name": row.ak_name or "",
                    "request_id": row.request_id or "",
                }
                for row in rows
            ]
        except Exception as e:
            logger.warning("MCP audit PG 查询失败，回退内存: %s", e)
            return self._query_from_memory(tool_name, key_id, limit)
        finally:
            if session:
                session.close()

    def _query_from_memory(
        self,
        tool_name: str | None,
        key_id: str | None,
        limit: int,
    ) -> list[dict]:
        """从内存查询审计日志（fallback）。"""
        filtered = self._entries
        if tool_name is not None:
            filtered = [e for e in filtered if e.tool_name == tool_name]
        if key_id is not None:
            filtered = [e for e in filtered if e.key_id == key_id]
        return [
            {
                "entry_id": e.entry_id,
                "tool_name": e.tool_name,
                "sanitized_arguments": e.sanitized_arguments,
                "result_summary": e.result_summary,
                "duration_ms": e.duration_ms,
                "success": e.success,
                "error_message": e.error,
                "timestamp": e.timestamp.isoformat(),
                "key_id": e.key_id,
                "key_name": e.key_name,
                "request_id": e.request_id,
            }
            for e in filtered[-limit:]
        ]

    def cleanup(self, retention_hours: int | float | None = None) -> int:
        """清理过期审计日志。

        同时清理内存和 PG 中 created_at < cutoff 的记录。

        Args:
            retention_hours: 保留时间（小时），None 使用默认值

        Returns:
            清除的条数
        """
        hours = retention_hours if retention_hours is not None else self._retention_hours
        cutoff = datetime.now(UTC) - timedelta(hours=hours)

        # 清理内存
        before = len(self._entries)
        self._entries = [e for e in self._entries if e.timestamp >= cutoff]
        removed = before - len(self._entries)

        # 清理 PG
        if self._db_session_factory:
            self.flush()
            session = None
            try:
                from sqlalchemy import delete

                from reqradar.kernel.models import MCPToolCall

                session = self._db_session_factory()
                result = session.execute(delete(MCPToolCall).where(MCPToolCall.created_at < cutoff))
                session.commit()
                removed += result.rowcount or 0
            except Exception as e:
                logger.warning("MCP audit PG 清理失败: %s", e)
            finally:
                if session:
                    session.close()

        if removed > 0:
            logger.info("审计日志清理: 删除 %d 条过期记录", removed)
        return removed
