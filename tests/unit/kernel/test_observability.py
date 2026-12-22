"""可观测性工具单测：request_id/trace_id 透传与上下文清理。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from reqradar.kernel.observability import (
    get_request_id,
    get_trace_id,
    observe_request,
)


class FakeRequest:
    def __init__(self, headers=None, path="/api/v2/test"):
        self.headers = headers or {}
        self.method = "GET"
        self.url = SimpleNamespace(path=path)
        self.state = SimpleNamespace()


class FakeResponse:
    def __init__(self):
        self.status_code = 200
        self.headers: dict[str, str] = {}


def test_observe_request_generates_and_propagates_ids():
    seen: dict = {}

    async def call_next(request):
        seen["request_id"] = get_request_id()
        seen["trace_id"] = get_trace_id()
        return FakeResponse()

    req = FakeRequest(headers={"X-Request-Id": "rid-1", "X-Trace-Id": "tid-1"})
    resp = asyncio.run(observe_request(req, call_next, service="api-service"))
    assert seen == {"request_id": "rid-1", "trace_id": "tid-1"}
    assert resp.headers["X-Request-Id"] == "rid-1"
    assert resp.headers["X-Trace-Id"] == "tid-1"
    # 请求结束后上下文清理
    assert get_request_id() == ""
    assert get_trace_id() == ""


def test_observe_request_generates_ids_when_missing():
    async def call_next(request):
        assert get_request_id()
        assert get_trace_id() == get_request_id()
        return FakeResponse()

    resp = asyncio.run(observe_request(FakeRequest(), call_next, service="x"))
    assert resp.headers["X-Request-Id"]
    assert resp.headers["X-Trace-Id"] == resp.headers["X-Request-Id"]


def test_configure_service_logging_json_contains_context(monkeypatch):
    import json
    import logging

    from reqradar.kernel.observability import (
        configure_service_logging,
        reset_request_context,
        set_request_context,
    )

    root = logging.getLogger()
    original_handlers = list(root.handlers)
    original_level = root.level
    try:
        monkeypatch.setenv("OBS_LOG_FORMAT", "json")
        monkeypatch.setenv("LOG_LEVEL", "INFO")
        configure_service_logging("test-svc", force=True)
        tokens = set_request_context("rid-log", "tid-log", "test-svc")
        try:
            handler = root.handlers[0]
            record = logging.LogRecord(
                "test.logger", logging.INFO, __file__, 1, "hello", (), None
            )
            handler.filter(record)
            formatted = handler.format(record)
        finally:
            reset_request_context(tokens)
        data = json.loads(formatted)
        assert data["service"] == "test-svc"
        assert data["message"] == "hello"
        assert data["request_id"] == "rid-log"
        assert data["trace_id"] == "tid-log"
    finally:
        root.handlers = original_handlers
        root.setLevel(original_level)
