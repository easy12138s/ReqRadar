"""knowledge-service HTTP 客户端单元测试（MockTransport，不依赖真实服务）。"""

from __future__ import annotations

import json
import uuid

import httpx
import pytest

from reqradar.infrastructure.knowledge import (
    KnowledgeServiceClient,
    KnowledgeServiceError,
    build_service_principal,
    build_user_principal,
)


def _make_client(handler, **kw):
    transport = httpx.MockTransport(handler)
    return KnowledgeServiceClient(
        service_id="cognitive-rt",
        base_url="http://knowledge.test",
        transport=transport,
        credential="test-secret",
        **kw,
    )


@pytest.mark.asyncio
async def test_signed_request_headers_and_query():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = request.content
        return httpx.Response(200, json={"ok": True, "echo": json.loads(request.content or b"{}")})

    client = _make_client(handler)
    pid = uuid.uuid4()
    principal = build_user_principal(actor_id="user-1", project_id=str(pid), role="pm")
    result = await client.search(principal, str(pid), "鉴权", node_types=["Glossary"], top_k=3)
    assert result["ok"] is True
    assert result["echo"]["query"] == "鉴权"
    headers = {k.lower(): v for k, v in captured["headers"].items()}
    assert headers["x-knowledge-service"] == "cognitive-rt"
    assert headers["x-knowledge-signature"]
    assert headers["x-knowledge-principal"]
    assert headers["x-request-id"] if "x-request-id" in headers else True
    assert "project_id" not in captured["url"]  # search 为 POST body
    await client.close()


@pytest.mark.asyncio
async def test_error_envelope_mapped_to_exception():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={
                "error": {
                    "code": "PROJECT_FORBIDDEN",
                    "message": "无权访问",
                    "details": {"project_id": "p"},
                }
            },
        )

    client = _make_client(handler)
    principal = build_service_principal(project_id=uuid.uuid4(), caller_service="cognitive-rt")
    with pytest.raises(KnowledgeServiceError) as exc:
        await client.get_node(principal, str(uuid.uuid4()))
    assert exc.value.status_code == 403
    assert exc.value.code == "PROJECT_FORBIDDEN"
    assert exc.value.details == {"project_id": "p"}
    await client.close()


@pytest.mark.asyncio
async def test_network_failure_maps_to_503():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client = _make_client(handler)
    principal = build_service_principal(project_id=uuid.uuid4(), caller_service="cognitive-rt")
    with pytest.raises(KnowledgeServiceError) as exc:
        await client.search(principal, str(uuid.uuid4()), "x")
    assert exc.value.status_code == 503
    assert exc.value.code == "KNOWLEDGE_UNAVAILABLE"
    await client.close()


def test_principal_helpers():
    pid = uuid.uuid4()
    p = build_user_principal(actor_id="u", project_id=str(pid), role="pm", key_id="k")
    assert p.project_scope == frozenset({pid})
    assert p.role == "pm"
    assert p.key_id == "k"
    admin = build_user_principal(actor_id="a", role="admin")
    assert admin.project_scope is None
    svc = build_service_principal(project_id=pid, caller_service="cognitive-rt")
    assert svc.project_scope == frozenset({pid})
    assert svc.role == "service"
