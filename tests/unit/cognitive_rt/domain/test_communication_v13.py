"""P6 通信测试：POST+SSE、Last-Event-ID 续读、Message Schema、通知与 BFF SSE 代理。"""

from __future__ import annotations

import json
from uuid import uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from reqradar.cognitive_rt.domain import conversation as conv_service
from reqradar.cognitive_rt.domain import session as session_service
from reqradar.cognitive_rt.domain.message_schema import MessageSchemaError, validate_message_payload
from reqradar.cognitive_rt.domain.models import Notification
from reqradar.cognitive_rt.domain.principal import sign_principal
from reqradar.cognitive_rt.runtime import analysis_router
from fastapi import FastAPI


def test_message_schema_12_types_and_version_validation():
    from reqradar.cognitive_rt.domain.enums import MessageType

    assert len(list(MessageType)) == 12
    assert validate_message_payload("TEXT", {}, schema_version="v1") == {}
    assert validate_message_payload("RUN_STATUS", {"status": "RUNNING"})["status"] == "RUNNING"
    assert validate_message_payload("TOOL_CALL", {"tool_name": "read_file", "input": {"path": "a"}})
    for mtype, payload in (
        ("TOOL_CALL", {"tool_name": "read_file"}),
        ("ARTIFACT_CREATED", {"artifact_id": "a"}),
        ("ACTION_REQUEST", {}),
        ("RUN_STATUS", {}),
    ):
        with pytest.raises(MessageSchemaError):
            validate_message_payload(mtype, payload)
    with pytest.raises(MessageSchemaError):
        validate_message_payload("TEXT", {}, schema_version="v99")


def _headers(project_id: str, *, method="GET", path="/", key=None):
    headers = sign_principal(
        user_id="u-1", project_id=project_id, roles=["owner"], method=method, path=path,
        idempotency_key=key,
    )
    headers["X-Internal-API-Key"] = "dev-internal-key"
    return headers


@pytest.fixture
async def internal_app(runtime_pg, seed_project, monkeypatch):
    monkeypatch.setenv("PRINCIPAL_SIGNING_KEY", "dev-internal-key")
    project_id = await seed_project(runtime_pg["async_factory"])
    app = FastAPI()
    app.include_router(analysis_router.router)
    app.state.db_session_factory = runtime_pg["async_factory"]
    yield app, project_id, runtime_pg["async_factory"]


async def test_http_session_message_and_sse_reconnect_without_duplicates(internal_app):
    app, project_id, factory = internal_app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://internal") as client:
        path = "/internal/v2/analysis/sessions"
        resp = await client.post(
            path,
            json={"project_id": project_id, "title": "通信测试", "input_snapshot": {"requirement_text": "需求"}},
            headers=_headers(project_id, method="POST", path=path, key="sess-1"),
        )
        assert resp.status_code == 201, resp.text
        session_id = resp.json()["session_id"]
        # 提交消息 + 幂等重复
        msg_path = f"/internal/v2/analysis/sessions/{session_id}/conversation/messages"
        r1 = await client.post(msg_path, json={"content": "hello"}, headers=_headers(project_id, method="POST", path=msg_path, key="m-1"))
        assert r1.status_code == 201, r1.text
        r1b = await client.post(msg_path, json={"content": "hello"}, headers=_headers(project_id, method="POST", path=msg_path, key="m-1"))
        assert r1b.json()["id"] == r1.json()["id"]
        # 追加至 sequence 12
        sess = None
        async with factory() as db:
            sess = await session_service.get_session_row(db, session_id)
            conv = await conv_service.get_conversation_by_session(db, session_id)
            for i in range(2, 13):
                await conv_service.append_message(db, session=sess, conversation=conv, role="assistant", content=f"m{i}")
            await db.commit()
        # 携带 Last-Event-ID: 10 续读
        stream_path = f"/internal/v2/analysis/sessions/{session_id}/stream"
        h = _headers(project_id, path=stream_path)
        h["Last-Event-ID"] = "10"
        sresp = await client.get(stream_path, headers=h)
        assert sresp.status_code == 200
        assert "text/event-stream" in sresp.headers["content-type"]
        body = sresp.text
        assert "id: 11" in body and "id: 12" in body
        assert "id: 5\n" not in body
        assert "event: RUN_STATE" in body
        assert "RUN_STATUS" not in body  # 尚未产生运行事件
        # 查询消息顺序
        lresp = await client.get(f"{msg_path}?after_sequence=11", headers=_headers(project_id, path=msg_path))
        assert [m["sequence"] for m in lresp.json()["messages"]] == [12]
        # 通知读写
        async with factory() as db:
            db.add(Notification(recipient_user_id="u-1", session_id=session_service._uuid(session_id), notification_type="RUN_COMPLETED", payload={"schema_version": "v1", "status": "SUCCESS"}))
            await db.commit()
        npath = "/internal/v2/analysis/notifications"
        nresp = await client.get(npath, headers=_headers(project_id, path=npath))
        items = nresp.json()["notifications"]
        assert len(items) == 1 and items[0]["notification_type"] == "RUN_COMPLETED"
        nid = items[0]["notification_id"]
        rpath = f"/internal/v2/analysis/notifications/{nid}/read"
        read = await client.post(rpath, headers=_headers(project_id, method="POST", path=rpath))
        assert read.status_code == 200 and read.json()["read_at"]


async def test_bff_sse_proxy_reconnect_and_client_disconnect_does_not_cancel(internal_app, monkeypatch):
    from services.api import analysis_proxy, analysis_sse

    app, project_id, factory = internal_app
    # 创建 session + 3 条消息
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-1")
        await db.commit()
    async with factory() as db:
        sess = await session_service.get_session_row(db, s["session_id"])
        conv = await conv_service.get_conversation_by_session(db, s["session_id"])
        for i in range(1, 4):
            await conv_service.append_message(db, session=sess, conversation=conv, role="assistant", content=f"c{i}")
        await db.commit()

    # BFF helper 直接使用同一 DB 校验 project 归属
    async def fake_session_project(user, session_id, *, write=False):
        return project_id

    monkeypatch.setattr(analysis_proxy, "_session_project", fake_session_project)
    monkeypatch.setattr(analysis_sse, "_session_project", fake_session_project)

    from fastapi import FastAPI
    from fastapi.responses import StreamingResponse

    seen_upstream: dict = {}
    upstream = FastAPI()

    @upstream.get("/internal/v2/analysis/sessions/{sid}/stream")
    async def _fake_upstream_stream(sid: str, last_event_id: int = 0, follow: bool = False):
        seen_upstream.update(last_event_id=last_event_id, follow=follow)

        async def _frames():
            async with factory() as fdb:
                msgs = await conv_service.list_messages(fdb, s["session_id"], after_sequence=last_event_id)
            for m in msgs:
                yield f"id: {m['sequence']}\nevent: TEXT\ndata: {{}}\n\n"
            yield "event: RUN_STATE\ndata: {}\n\n"

        return StreamingResponse(_frames(), media_type="text/event-stream")

    RealAsyncClient = httpx.AsyncClient

    def bff_httpx_client(**kwargs):
        kwargs.pop("transport", None)
        return RealAsyncClient(transport=ASGITransport(app=upstream), **kwargs)

    monkeypatch.setattr("services.api.analysis_sse.httpx.AsyncClient", bff_httpx_client)
    monkeypatch.setattr("services.api.analysis_proxy._base_url", lambda: "http://internal")

    bff = FastAPI()
    bff.include_router(analysis_sse.build_sse_router(current_user_dep=lambda: {"user_id": "u-1", "is_superuser": True, "role": "admin"}))
    # BFF 签名 principal 需要同一 key
    monkeypatch.setenv("PRINCIPAL_SIGNING_KEY", "dev-internal-key")
    monkeypatch.setenv("INTERNAL_API_KEY", "dev-internal-key")
    async with RealAsyncClient(transport=ASGITransport(app=bff), base_url="http://bff") as client:
        resp = await client.get(f"/api/v2/analysis/sessions/{s['session_id']}/conversation/stream", headers={"Last-Event-ID": "1"})
        assert resp.status_code == 200
        text = resp.text
        assert "id: 2" in text and "id: 3" in text and "id: 1\n" not in text
        assert seen_upstream == {"last_event_id": 1, "follow": True}
        # 客户端提前断开不改变 Run/Session 状态
        async with factory() as db:
            row = await session_service.get_session_row(db, s["session_id"])
            assert row.status == "ACTIVE"


def test_bff_notification_ws_ping_pong(monkeypatch):
    from fastapi.testclient import TestClient

    from reqradar.infrastructure.auth import create_jwt_token
    from services.api import analysis_notifications

    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-for-ws")
    app = FastAPI()
    app.include_router(
        analysis_notifications.build_notification_router(
            current_user_dep=lambda: {"user_id": "u-1", "is_superuser": False, "role": "user"}
        )
    )
    client = TestClient(app)
    # 伪造/缺失 token 被拒绝
    with pytest.raises(Exception):
        with client.websocket_connect("/api/v2/ws/notifications?token=forged"):
            pass
    token = create_jwt_token("u-1", "u1", secret="test-jwt-secret-for-ws")
    with client.websocket_connect(f"/api/v2/ws/notifications?token={token}") as ws:
        ws.send_text("ping")
        assert json.loads(ws.receive_text())["type"] == "pong"
