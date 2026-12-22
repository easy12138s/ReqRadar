"""跨服务轻量可观测性工具：结构化 JSON 日志 + request_id/trace_id 透传。

- `configure_service_logging(service)`：按 LOG_LEVEL / OBS_LOG_FORMAT 配置 stdlib 日志
  （json 输出单行 JSON，包含 timestamp/level/logger/service/message/request_id/trace_id）；
- `observe_request(request, call_next, service)`：FastAPI 中间件函数，生成/透传
  X-Request-Id、X-Trace-Id，写入 ContextVar 并在响应头返回，同时记录请求耗时日志。
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime

_request_id_var: ContextVar[str] = ContextVar("reqradar_request_id", default="")
_trace_id_var: ContextVar[str] = ContextVar("reqradar_trace_id", default="")
_service_name_var: ContextVar[str] = ContextVar("reqradar_service_name", default="")


def get_request_id() -> str:
    return _request_id_var.get()


def get_trace_id() -> str:
    return _trace_id_var.get()


def set_request_context(request_id: str, trace_id: str, service: str = "") -> tuple:
    return (
        _request_id_var.set(request_id),
        _trace_id_var.set(trace_id),
        _service_name_var.set(service),
    )


def reset_request_context(tokens: tuple) -> None:
    _service_name_var.reset(tokens[2])
    _trace_id_var.reset(tokens[1])
    _request_id_var.reset(tokens[0])


class _ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = getattr(record, "request_id", "") or get_request_id()
        record.trace_id = getattr(record, "trace_id", "") or get_trace_id()
        record.service = getattr(record, "service", "") or _service_name_var.get()
        return True


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "service": getattr(record, "service", ""),
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", ""),
            "trace_id": getattr(record, "trace_id", ""),
        }
        for key in ("method", "path", "status_code", "duration_ms"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_service_logging(service: str, *, force: bool = False) -> None:
    """配置服务日志；force=False 时只在 OBS_LOG_FORMAT=json 或尚无 handler 时配置。"""
    root = logging.getLogger()
    if (
        root.handlers
        and not force
        and os.environ.get("OBS_LOG_FORMAT", "console").lower() != "json"
    ):
        return
    level_name = os.environ.get("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    fmt = os.environ.get("OBS_LOG_FORMAT", "console").lower()
    handler = logging.StreamHandler()
    handler.addFilter(_ContextFilter())
    if fmt == "json":
        handler.setFormatter(_JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s [%(request_id)s] %(message)s")
        )
    root.handlers = [handler]
    root.setLevel(level)


async def observe_request(request, call_next, *, service: str = ""):
    """FastAPI 中间件实现：request_id/trace_id 透传 + 访问日志。"""
    request_id = (
        request.headers.get("X-Request-Id")
        or getattr(getattr(request, "state", None), "request_id", None)
        or uuid.uuid4().hex
    )
    trace_id = request.headers.get("X-Trace-Id") or request_id
    tokens = set_request_context(request_id, trace_id, service)
    start = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = int(getattr(response, "status_code", 200))
        response.headers["X-Request-Id"] = request_id
        response.headers["X-Trace-Id"] = trace_id
        return response
    finally:
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        logging.getLogger("reqradar.access").info(
            "request_completed",
            extra={
                "method": request.method,
                "path": getattr(getattr(request, "url", None), "path", ""),
                "status_code": status_code,
                "duration_ms": duration_ms,
            },
        )
        reset_request_context(tokens)
