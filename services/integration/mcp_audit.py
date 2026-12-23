"""MCP 审计日志 — 工具调用记录、脱敏、异步持久化与查询。"""

from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

logger = logging.getLogger(__name__)

MCP_TOOL_CALLS: Any = None
MCP_TOOL_DURATION: Any = None
MCP_TOOL_OUTCOME: Any = None
MCP_RESPONSE_CHARS: Any = None
MCP_RETURNED_COUNT: Any = None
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
        buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
    )
    MCP_TOOL_OUTCOME = Counter(
        "reqradar_mcp_tool_outcome_total",
        "MCP 工具调用结果（success/degraded/error）",
        ["tool", "outcome"],
    )
    MCP_RESPONSE_CHARS = Histogram(
        "reqradar_mcp_response_chars",
        "MCP 工具响应字符数",
        ["tool"],
        buckets=(128, 512, 1024, 2048, 4096, 8192, 16384, 65536),
    )
    MCP_RETURNED_COUNT = Histogram(
        "reqradar_mcp_returned_count",
        "MCP 工具返回条目数",
        ["tool"],
        buckets=(0, 1, 3, 5, 10, 20, 50, 100, 200),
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
        "access_key",
        "raw_key",
    }
)
_REDACTED = "***REDACTED***"
_QUERY_PREVIEW_CHARS = 80
_TEXT_PREVIEW_CHARS = 120
_MAX_DEPTH = 6
_MAX_LIST_ITEMS = 20
_MAX_DICT_KEYS = 30


def _summarize_text(value: str, limit: int) -> Any:
    if len(value) <= limit:
        return value
    return {
        "length": len(value),
        "preview": value[: limit - 1] + "…",
        "truncated": True,
    }


def _sanitize_value(key: str, value: Any, depth: int) -> Any:
    key_lower = str(key).lower()
    if any(kw in key_lower for kw in _SENSITIVE_KEYWORDS):
        return _REDACTED
    if isinstance(value, dict):
        if depth >= _MAX_DEPTH:
            return {"_truncated": True}
        result: dict[str, Any] = {}
        for idx, (k, v) in enumerate(value.items()):
            if idx >= _MAX_DICT_KEYS:
                result["_omitted_keys"] = max(0, len(value) - _MAX_DICT_KEYS)
                break
            result[str(k)] = _sanitize_value(str(k), v, depth + 1)
        return result
    if isinstance(value, list):
        items = [_sanitize_value(key, item, depth + 1) for item in value[:_MAX_LIST_ITEMS]]
        if len(value) > _MAX_LIST_ITEMS:
            items.append({"_omitted_count": len(value) - _MAX_LIST_ITEMS})
        return items
    if isinstance(value, str):
        if key_lower == "query":
            return _summarize_text(value, _QUERY_PREVIEW_CHARS)
        if key_lower in {"content", "note", "body", "text", "prompt"}:
            return _summarize_text(value, 240)
        return _summarize_text(value, 500)
    return value


def sanitize_arguments(args: dict) -> dict:
    """递归脱敏与限制体积；query/content 默认只保存摘要与长度。"""
    if not isinstance(args, dict):
        return {"_value": _sanitize_value("args", args, 0)}
    return _sanitize_value("args", args, 0)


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
    trace_id: str = ""
    project_id: str = ""
    success: bool = True
    outcome: str = "success"
    error_code: str = ""
    error: str = ""
    response_chars: int = 0
    returned_count: int = 0
    degraded_reason: str = ""
    detail: dict = field(default_factory=dict)


def _safe_uuid(value: object) -> UUID | None:
    if isinstance(value, UUID):
        return value
    if not value:
        return None
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _parse_dt(value: str | datetime | None) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


class AuditLog:
    """MCP 审计日志：内存缓存 + 异步 PG 持久化。"""

    def __init__(self, max_entries: int = 10000, retention_hours: int = 72) -> None:
        self._entries: list[AuditEntry] = []
        self._max_entries = max_entries
        self._retention_hours = retention_hours
        self._db_session_factory: Any = None
        self._write_queue: queue.Queue[AuditEntry | None] = queue.Queue()
        self._writer_thread: threading.Thread | None = None
        self._state_lock = threading.Lock()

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
                    project_id=_safe_uuid(entry.project_id),
                    tool_name=entry.tool_name,
                    request_id=entry.request_id or None,
                    trace_id=entry.trace_id or None,
                    arguments_json=entry.sanitized_arguments,
                    result_summary=entry.result_summary[:500],
                    outcome=entry.outcome,
                    duration_ms=entry.duration_ms,
                    response_chars=max(0, int(entry.response_chars or 0)),
                    returned_count=max(0, int(entry.returned_count or 0)),
                    degraded_reason=entry.degraded_reason[:1000] if entry.degraded_reason else None,
                    detail=entry.detail or {},
                    success=entry.success,
                    error_code=entry.error_code or None,
                    error_message=entry.error[:1000] if entry.error else None,
                )
            )
            session.commit()
        except Exception as e:
            if session is not None:
                try:
                    session.rollback()
                except Exception:
                    pass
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
        trace_id: str = "",
        project_id: str = "",
        success: bool = True,
        error: str = "",
        outcome: str | None = None,
        response_chars: int = 0,
        returned_count: int = 0,
        degraded_reason: str = "",
        detail: dict | None = None,
        error_code: str = "",
    ) -> AuditEntry:
        """记录一次工具调用。"""
        import secrets

        normalized_outcome = str(outcome or ("success" if success else "error")).lower()
        if normalized_outcome not in {"success", "degraded", "error"}:
            normalized_outcome = "error" if not success else "success"
        entry = AuditEntry(
            entry_id=secrets.token_hex(8),
            tool_name=tool_name,
            sanitized_arguments=sanitize_arguments(arguments),
            result_summary=result_summary,
            duration_ms=duration_ms,
            key_id=key_id,
            key_name=key_name,
            request_id=request_id,
            trace_id=trace_id,
            project_id=project_id,
            success=bool(success and normalized_outcome != "error"),
            outcome=normalized_outcome,
            error_code=error_code,
            error=error,
            response_chars=max(0, int(response_chars or 0)),
            returned_count=max(0, int(returned_count or 0)),
            degraded_reason=degraded_reason,
            detail=detail or {},
        )
        with self._state_lock:
            self._entries.append(entry)
            if len(self._entries) > self._max_entries:
                self._entries = self._entries[-self._max_entries :]

        status_label = "success" if entry.success else "error"
        if MCP_TOOL_CALLS is not None:
            try:
                MCP_TOOL_CALLS.labels(tool=tool_name, status=status_label).inc()
            except Exception:  # noqa: BLE001
                pass
        if MCP_TOOL_OUTCOME is not None:
            try:
                MCP_TOOL_OUTCOME.labels(tool=tool_name, outcome=normalized_outcome).inc()
            except Exception:  # noqa: BLE001
                pass
        if MCP_TOOL_DURATION is not None:
            try:
                MCP_TOOL_DURATION.labels(tool=tool_name).observe(max(0.0, duration_ms / 1000.0))
            except Exception:  # noqa: BLE001
                pass
        if MCP_RESPONSE_CHARS is not None:
            try:
                MCP_RESPONSE_CHARS.labels(tool=tool_name).observe(max(0, entry.response_chars))
            except Exception:  # noqa: BLE001
                pass
        if MCP_RETURNED_COUNT is not None:
            try:
                MCP_RETURNED_COUNT.labels(tool=tool_name).observe(max(0, entry.returned_count))
            except Exception:  # noqa: BLE001
                pass

        if self._db_session_factory:
            self._write_queue.put(entry)
        logger.info(
            "审计记录: tool=%s, outcome=%s, duration=%dms, chars=%d",
            tool_name,
            normalized_outcome,
            duration_ms,
            entry.response_chars,
        )
        return entry

    def query(
        self,
        tool_name: str | None = None,
        key_id: str | None = None,
        limit: int = 100,
        *,
        offset: int = 0,
        outcome: str | None = None,
        status: str | None = None,
        request_id: str | None = None,
        q: str | None = None,
        since: str | datetime | None = None,
        until: str | datetime | None = None,
    ) -> list[dict]:
        """查询审计日志，优先 PG，失败回退内存。"""
        entries, _ = self.query_page(
            tool_name=tool_name,
            key_id=key_id,
            limit=limit,
            offset=offset,
            outcome=outcome,
            status=status,
            request_id=request_id,
            q=q,
            since=since,
            until=until,
        )
        return entries

    def query_page(
        self,
        tool_name: str | None = None,
        key_id: str | None = None,
        limit: int = 100,
        *,
        offset: int = 0,
        outcome: str | None = None,
        status: str | None = None,
        request_id: str | None = None,
        q: str | None = None,
        since: str | datetime | None = None,
        until: str | datetime | None = None,
    ) -> tuple[list[dict], int]:
        normalized_outcome = outcome
        if normalized_outcome is None and status:
            if status == "success":
                normalized_outcome = "success"
            elif status in {"failed", "error"}:
                normalized_outcome = "error"
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        if self._db_session_factory:
            self.flush()
            return self._query_from_pg(
                tool_name=tool_name,
                key_id=key_id,
                limit=limit,
                offset=offset,
                outcome=normalized_outcome,
                request_id=request_id,
                q=q,
                since=since,
                until=until,
            )
        rows = self._filter_memory(
            tool_name=tool_name,
            key_id=key_id,
            outcome=normalized_outcome,
            request_id=request_id,
            q=q,
            since=since,
            until=until,
        )
        total = len(rows)
        page = rows[offset : offset + limit]
        return [self._entry_to_dict(e) for e in page], total

    def _filter_memory(
        self,
        *,
        tool_name: str | None,
        key_id: str | None,
        outcome: str | None,
        request_id: str | None,
        q: str | None,
        since: str | datetime | None,
        until: str | datetime | None,
    ) -> list[AuditEntry]:
        since_dt = _parse_dt(since)
        until_dt = _parse_dt(until)
        keyword = str(q or "").strip().lower()
        rows = list(self._entries)
        if tool_name is not None:
            rows = [e for e in rows if e.tool_name == tool_name]
        if key_id is not None:
            rows = [e for e in rows if e.key_id == key_id]
        if outcome is not None:
            rows = [e for e in rows if e.outcome == outcome]
        if request_id:
            rows = [e for e in rows if e.request_id == request_id]
        if keyword:
            rows = [
                e
                for e in rows
                if keyword in f"{e.tool_name} {e.result_summary} {e.error} {e.key_name}".lower()
            ]
        if since_dt is not None:
            rows = [e for e in rows if e.timestamp >= since_dt]
        if until_dt is not None:
            rows = [e for e in rows if e.timestamp < until_dt]
        return rows

    @staticmethod
    def _entry_to_dict(e: AuditEntry) -> dict:
        return {
            "entry_id": e.entry_id,
            "tool_name": e.tool_name,
            "sanitized_arguments": e.sanitized_arguments,
            "result_summary": e.result_summary,
            "duration_ms": e.duration_ms,
            "success": e.success,
            "outcome": e.outcome,
            "error_code": e.error_code,
            "error_message": e.error,
            "timestamp": e.timestamp.isoformat(),
            "key_id": e.key_id,
            "key_name": e.key_name,
            "request_id": e.request_id,
            "trace_id": e.trace_id,
            "project_id": e.project_id,
            "response_chars": e.response_chars,
            "returned_count": e.returned_count,
            "degraded_reason": e.degraded_reason,
            "detail": e.detail,
        }

    def _query_from_pg(
        self,
        *,
        tool_name: str | None,
        key_id: str | None,
        limit: int,
        offset: int = 0,
        outcome: str | None = None,
        request_id: str | None = None,
        q: str | None = None,
        since: str | datetime | None = None,
        until: str | datetime | None = None,
    ) -> tuple[list[dict], int]:
        """从 PG 查询审计日志（分页 + 过滤）。"""
        session = None
        try:
            from sqlalchemy import func, or_, select

            from reqradar.kernel.models import MCPAccessKey, MCPToolCall

            session = self._db_session_factory()
            stmt = (
                select(
                    MCPToolCall.id,
                    MCPToolCall.project_id,
                    MCPToolCall.tool_name,
                    MCPToolCall.request_id,
                    MCPToolCall.trace_id,
                    MCPToolCall.arguments_json,
                    MCPToolCall.result_summary,
                    MCPToolCall.outcome,
                    MCPToolCall.duration_ms,
                    MCPToolCall.response_chars,
                    MCPToolCall.returned_count,
                    MCPToolCall.degraded_reason,
                    MCPToolCall.detail,
                    MCPToolCall.success,
                    MCPToolCall.error_code,
                    MCPToolCall.error_message,
                    MCPToolCall.created_at,
                    MCPAccessKey.key_id.label("ak_key_id"),
                    MCPAccessKey.name.label("ak_name"),
                )
                .outerjoin(MCPAccessKey, MCPToolCall.access_key_id == MCPAccessKey.id)
                .order_by(MCPToolCall.created_at.desc(), MCPToolCall.id.desc())
            )
            count_stmt = (
                select(func.count(MCPToolCall.id))
                .select_from(MCPToolCall)
                .outerjoin(MCPAccessKey, MCPToolCall.access_key_id == MCPAccessKey.id)
            )
            clauses = []
            if tool_name is not None:
                clauses.append(MCPToolCall.tool_name == tool_name)
            if key_id is not None:
                clauses.append(MCPAccessKey.key_id == key_id)
            if outcome is not None:
                clauses.append(MCPToolCall.outcome == outcome)
            if request_id:
                clauses.append(MCPToolCall.request_id == request_id)
            since_dt = _parse_dt(since)
            until_dt = _parse_dt(until)
            if since_dt is not None:
                clauses.append(MCPToolCall.created_at >= since_dt)
            if until_dt is not None:
                clauses.append(MCPToolCall.created_at < until_dt)
            keyword = str(q or "").strip()
            if keyword:
                like = f"%{keyword}%"
                clauses.append(
                    or_(
                        MCPToolCall.tool_name.ilike(like),
                        MCPToolCall.result_summary.ilike(like),
                        MCPToolCall.error_message.ilike(like),
                        MCPAccessKey.name.ilike(like),
                        MCPToolCall.request_id.ilike(like),
                    )
                )
            if clauses:
                stmt = stmt.where(*clauses)
                count_stmt = count_stmt.where(*clauses)
            total = int(session.execute(count_stmt).scalar_one() or 0)
            rows = session.execute(stmt.offset(offset).limit(limit)).all()
            return [
                {
                    "entry_id": str(row.id),
                    "project_id": str(row.project_id) if row.project_id else "",
                    "tool_name": row.tool_name,
                    "sanitized_arguments": row.arguments_json or {},
                    "result_summary": row.result_summary,
                    "duration_ms": row.duration_ms,
                    "success": bool(row.success),
                    "outcome": row.outcome or ("success" if row.success else "error"),
                    "error_code": row.error_code or "",
                    "error_message": row.error_message,
                    "timestamp": row.created_at.isoformat() if row.created_at else "",
                    "key_id": row.ak_key_id or "",
                    "key_name": row.ak_name or "",
                    "request_id": row.request_id or "",
                    "trace_id": row.trace_id or "",
                    "response_chars": int(row.response_chars or 0),
                    "returned_count": int(row.returned_count or 0),
                    "degraded_reason": row.degraded_reason or "",
                    "detail": row.detail or {},
                }
                for row in rows
            ], total
        except Exception as e:
            logger.warning("MCP audit PG 查询失败，回退内存: %s", e)
            rows = self._filter_memory(
                tool_name=tool_name,
                key_id=key_id,
                outcome=outcome,
                request_id=request_id,
                q=q,
                since=since,
                until=until,
            )
            total = len(rows)
            page = rows[offset : offset + limit]
            return [self._entry_to_dict(e) for e in page], total
        finally:
            if session:
                session.close()

    def cleanup(self, retention_hours: int | float | None = None) -> int:
        """清理过期审计日志（内存 + PG）。"""
        hours = retention_hours if retention_hours is not None else self._retention_hours
        cutoff = datetime.now(UTC) - timedelta(hours=hours)

        with self._state_lock:
            before = len(self._entries)
            self._entries = [e for e in self._entries if e.timestamp >= cutoff]
            removed = before - len(self._entries)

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
                if session is not None:
                    try:
                        session.rollback()
                    except Exception:
                        pass
                logger.warning("MCP audit PG 清理失败: %s", e)
            finally:
                if session:
                    session.close()

        if removed > 0:
            logger.info("审计日志清理: 删除 %d 条过期记录", removed)
        return removed
