"""Provider/Model 管理、测试接口与设置页桥接 API 测试。"""

from __future__ import annotations

import base64
import json
import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine as create_sync_engine
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

import reqradar.kernel.models  # noqa: F401
from reqradar.kernel.database import Base, create_engine, create_session_factory
from reqradar.kernel.models import (
    AnalysisRunRecord,
    LLMCallRecord,
    LLMModel,
    LLMProvider,
    OperationAuditLog,
    SystemConfig,
)
from reqradar.llm.adapters.fake import FakeAdapter
from reqradar.llm.contracts import LLMError, LLMErrorType, ModelResponse
from reqradar.llm.crypto import decrypt_secret

ADMIN_USER = {
    "user_id": "u-admin",
    "username": "admin",
    "email": "admin@example.com",
    "role": "admin",
    "is_superuser": True,
    "is_active": True,
    "project_scope": None,
    "project_roles": None,
}
NORMAL_USER = {
    "user_id": "u-normal",
    "username": "member",
    "email": "member@example.com",
    "role": "user",
    "is_superuser": False,
    "is_active": True,
    "project_scope": ["11111111-1111-1111-1111-111111111111"],
    "project_roles": {"11111111-1111-1111-1111-111111111111": "pm"},
}


def _key(byte: int) -> str:
    return base64.b64encode(bytes([byte]) * 32).decode()


@pytest.fixture()
def api_env(tmp_path, monkeypatch):
    import services.api.app as app_module
    from services.api.app import app, get_current_user, get_db_session

    db_path = tmp_path / "llm_api.db"
    sync_url = f"sqlite:///{db_path}"
    sync_engine = create_sync_engine(sync_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(sync_engine)
    async_url = f"sqlite+aiosqlite:///{db_path}"
    async_engine = create_engine(async_url)
    factory = create_session_factory(async_engine)
    app.state.db_session_factory = factory

    mock_service_client = AsyncMock()
    mock_service_client.reload_llm_config.return_value = {"reloaded": True}
    mock_service_client.get_mcp_config.return_value = {"mcp_running": False}
    orig_client = app_module.service_client
    app_module.service_client = mock_service_client

    async def _override_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_current_user] = lambda: ADMIN_USER
    monkeypatch.setenv("LLM_CREDENTIAL_MASTER_KEY", _key(1))
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_MODEL", "env-model")
    monkeypatch.setattr("services.api.app._start_time", 0.0)

    with TestClient(app, raise_server_exceptions=False) as client:
        yield {
            "client": client,
            "app": app,
            "factory": factory,
            "sync_factory": sessionmaker(bind=sync_engine, expire_on_commit=False),
            "sync_engine": sync_engine,
            "service_client": mock_service_client,
        }
    app.dependency_overrides.clear()
    app_module.service_client = orig_client


@pytest.mark.asyncio
async def test_env_seed_api_fixture_smoke(api_env):
    from reqradar.llm.env_seed import seed_default_llm_config_async

    result = await seed_default_llm_config_async(api_env["factory"])
    assert result["seeded"] is True


def test_provider_model_crud_masking_audit_and_admin_only(api_env):
    client = api_env["client"]
    app = api_env["app"]
    from services.api.app import get_current_user

    app.dependency_overrides[get_current_user] = lambda: NORMAL_USER
    assert client.get("/api/v2/llm/providers").status_code == 403
    assert client.get("/api/v2/llm/models").status_code == 403
    app.dependency_overrides[get_current_user] = lambda: ADMIN_USER

    resp = client.post(
        "/api/v2/llm/providers",
        json={
            "key": "p-openai",
            "name": "OpenAI",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-super-secret-1234",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    provider_id = body["id"]
    assert body["api_key_masked"] == "****1234"
    assert "sk-super-secret" not in resp.text
    assert body["last4"] == "1234"

    get_resp = client.get(f"/api/v2/llm/providers/{provider_id}")
    assert get_resp.status_code == 200
    assert "sk-super-secret" not in get_resp.text

    model_resp = client.post(
        "/api/v2/llm/models",
        json={
            "key": "m-gpt",
            "provider_id": provider_id,
            "name": "GPT",
            "model_id": "gpt-4o-mini",
            "capabilities": {"supports_tool_calling": True},
            "pricing": {
                "currency": "USD",
                "input_price_per_1k": 0.5,
                "output_price_per_1k": 1.5,
            },
        },
    )
    assert model_resp.status_code == 201, model_resp.text
    model_body = model_resp.json()
    assert model_body["capabilities"]["structured_output_kind"] == "prompt_json"
    assert model_body["pricing_snapshots"][0]["currency"] == "USD"
    model_id = model_body["id"]

    models = client.get("/api/v2/llm/models").json()
    assert models["total"] == 1
    pricing = client.post(
        f"/api/v2/llm/models/{model_id}/pricing",
        json={
            "currency": "cny",
            "input_price_per_1k": 3.0,
            "output_price_per_1k": 6.0,
        },
    )
    assert pricing.status_code == 201
    assert pricing.json()["currency"] == "CNY"
    history = client.get(f"/api/v2/llm/models/{model_id}/pricing").json()
    assert history["total"] == 2

    duplicate = client.post(
        "/api/v2/llm/models",
        json={"key": "m-gpt", "provider_id": provider_id, "name": "X", "model_id": "x"},
    )
    assert duplicate.status_code == 409

    import asyncio

    async def _audit_rows():
        async with api_env["factory"]() as session:
            return (await session.execute(select(OperationAuditLog))).scalars().all()

    audits = asyncio.run(_audit_rows())
    actions = {a.action for a in audits}
    assert {"llm_provider.create", "llm_model.create", "llm_pricing.create"} <= actions
    assert all("sk-super-secret" not in json.dumps(a.detail or {}) for a in audits)


def test_updated_provider_credentials_rejected_after_soft_delete(api_env):
    client = api_env["client"]
    created = client.post(
        "/api/v2/llm/providers",
        json={
            "key": "p-delete-creds",
            "name": "Delete Creds",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-old-secret-1111",
        },
    )
    assert created.status_code == 201, created.text
    provider_id = created.json()["id"]
    deleted = client.delete(f"/api/v2/llm/providers/{provider_id}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["delete_state"] == "soft_deleted"

    updated = client.put(
        f"/api/v2/llm/providers/{provider_id}/credentials",
        json={"api_key": "sk-new-secret-2222"},
    )
    assert updated.status_code == 409
    assert updated.json()["detail"]["error"]["code"] == "PROVIDER_DELETED"


def test_provider_ssrf_master_key_and_reference_protection(api_env, monkeypatch):
    client = api_env["client"]
    blocked = client.post(
        "/api/v2/llm/providers",
        json={"key": "p-private", "name": "Private", "base_url": "http://192.168.1.10:11434/v1"},
    )
    assert blocked.status_code == 400
    assert "内网" in blocked.text or "不允许" in blocked.text

    monkeypatch.delenv("LLM_CREDENTIAL_MASTER_KEY", raising=False)
    no_key = client.post(
        "/api/v2/llm/providers",
        json={
            "key": "p-nokey",
            "name": "NoKey",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-x-1234",
        },
    )
    assert no_key.status_code == 400
    assert no_key.json()["detail"]["error"]["code"] == "LLM_MASTER_KEY_NOT_CONFIGURED"

    monkeypatch.setenv("LLM_CREDENTIAL_MASTER_KEY", _key(1))
    created = client.post(
        "/api/v2/llm/providers",
        json={"key": "p-ref", "name": "Ref", "base_url": "https://api.openai.com/v1"},
    )
    assert created.status_code == 201
    provider_id = created.json()["id"]
    model = client.post(
        "/api/v2/llm/models",
        json={"key": "m-ref", "provider_id": provider_id, "name": "M", "model_id": "m"},
    )
    assert model.status_code == 201
    model_id = model.json()["id"]
    deleted = client.delete(f"/api/v2/llm/providers/{provider_id}")
    assert deleted.status_code == 409
    assert deleted.json()["detail"]["error"]["code"] == "PROVIDER_IN_USE"
    disabled = client.post(f"/api/v2/llm/models/{model_id}/disable")
    assert disabled.status_code == 200 and disabled.json()["enabled"] is False
    # 停用但未删除仍受引用保护
    assert client.delete(f"/api/v2/llm/providers/{provider_id}").status_code == 409
    soft = client.delete(f"/api/v2/llm/models/{model_id}")
    assert soft.status_code == 200 and soft.json()["delete_state"] == "soft_deleted"
    now_deleted = client.delete(f"/api/v2/llm/providers/{provider_id}")
    assert now_deleted.status_code == 200
    assert now_deleted.json()["delete_state"] == "soft_deleted"


def test_provider_credential_rotation(api_env, monkeypatch):
    client = api_env["client"]
    created = client.post(
        "/api/v2/llm/providers",
        json={
            "key": "p-rotate",
            "name": "Rotate",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-rotate-secret-5678",
        },
    )
    assert created.status_code == 201
    keyring = json.dumps({"active": "v2", "keys": {"v1": _key(1), "v2": _key(2)}})
    monkeypatch.setenv("LLM_CREDENTIAL_MASTER_KEY", keyring)
    resp = client.post("/api/v2/llm/credentials/rotate", json={})
    assert resp.status_code == 200
    assert resp.json()["rotated_providers"] == 1
    import asyncio

    async def _envelope():
        async with api_env["factory"]() as session:
            row = (
                await session.execute(select(LLMProvider).where(LLMProvider.key == "p-rotate"))
            ).scalar_one()
            return row.credentials_encrypted

    envelope = asyncio.run(_envelope())
    assert envelope["kid"] == "v2"
    decrypted = json.loads(decrypt_secret(envelope, keyring))
    assert decrypted["api_key"] == "sk-rotate-secret-5678"


def test_draft_test_endpoint_records_and_errors(api_env, monkeypatch):
    client = api_env["client"]
    from reqradar.llm import runtime as runtime_module

    private = client.post(
        "/api/v2/settings/llm/test",
        json={"base_url": "http://127.0.0.1:9999/v1", "api_key": "sk-x", "model": "m"},
    )
    assert private.status_code == 400

    adapter = FakeAdapter(
        [
            ModelResponse(content="pong"),
            LLMError(LLMErrorType.AUTH_ERROR, "bad key", retryable=False),
        ]
    )
    monkeypatch.setattr(runtime_module, "get_adapter", lambda protocol: adapter)
    ok_resp = client.post(
        "/api/v2/settings/llm/test",
        json={
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-test-1234",
            "model": "gpt-4",
        },
    )
    assert ok_resp.status_code == 200, ok_resp.text
    ok_body = ok_resp.json()
    assert ok_body["ok"] is True
    assert ok_body["message"] == "连接成功"
    assert ok_body["run_id"]
    assert len(ok_body["call_ids"]) == 1

    fail_resp = client.post(
        "/api/v2/settings/llm/test",
        json={
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-bad",
            "model": "gpt-4",
        },
    )
    assert fail_resp.status_code == 200
    fail_body = fail_resp.json()
    assert fail_body["ok"] is False
    assert fail_body["message"] == "API Key 无效"
    assert fail_body["error_type"] == "auth_error"

    import asyncio

    async def _records():
        async with api_env["factory"]() as session:
            runs = (await session.execute(select(AnalysisRunRecord))).scalars().all()
            calls = (await session.execute(select(LLMCallRecord))).scalars().all()
            return runs, calls

    runs, calls = asyncio.run(_records())
    assert len(runs) == 2 and all(r.task_type == "connection_test" for r in runs)
    assert all(r.project_id is None and r.session_id is None for r in runs)
    assert len(calls) == 2
    assert {c.task_type for c in calls} == {"connection_test"}


def test_saved_model_capability_test_records(api_env, monkeypatch):
    client = api_env["client"]
    created = client.post(
        "/api/v2/llm/providers",
        json={
            "key": "p-cap",
            "name": "Cap",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-cap-1234",
        },
    )
    provider_id = created.json()["id"]
    model = client.post(
        "/api/v2/llm/models",
        json={
            "key": "m-cap",
            "provider_id": provider_id,
            "name": "CapModel",
            "model_id": "cap-model",
            "capabilities": {"supports_tool_calling": True},
        },
    )
    model_id = model.json()["id"]
    from reqradar.llm import runtime as runtime_module

    adapter = FakeAdapter([ModelResponse(content="capability ok")])
    monkeypatch.setattr(runtime_module, "get_adapter", lambda protocol: adapter)
    resp = client.post(f"/api/v2/llm/models/{model_id}/capability-test", json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["run_id"]
    assert body["model"]["model_id"] == "cap-model"
    import asyncio

    async def _records():
        async with api_env["factory"]() as session:
            runs = (await session.execute(select(AnalysisRunRecord))).scalars().all()
            calls = (await session.execute(select(LLMCallRecord))).scalars().all()
            return runs, calls

    runs, calls = asyncio.run(_records())
    assert any(r.task_type == "capability_test" and r.project_id is None for r in runs)
    assert any(c.task_type == "capability_test" for c in calls)


def test_model_thinking_config_and_provider_test_require_model(api_env, monkeypatch):
    client = api_env["client"]
    monkeypatch.setenv("LLM_REASONING_EFFORT", "medium")
    from reqradar.llm import runtime as runtime_module

    provider = client.post(
        "/api/v2/llm/providers",
        json={
            "key": "p-thinking",
            "name": "Thinking",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-thinking",
        },
    ).json()
    provider_id = provider["id"]
    no_model = client.post(f"/api/v2/llm/providers/{provider_id}/test", json={})
    assert no_model.status_code == 400
    assert no_model.json()["detail"]["error"]["code"] == "PROVIDER_MODEL_REQUIRED"

    none_model = client.post(
        "/api/v2/llm/models",
        json={
            "key": "m-none",
            "provider_id": provider_id,
            "name": "No Thinking",
            "model_id": "glm-none",
            "capabilities": {"thinking_kind": "none"},
        },
    ).json()
    effort_model = client.post(
        "/api/v2/llm/models",
        json={
            "key": "m-effort",
            "provider_id": provider_id,
            "name": "Effort",
            "model_id": "glm-effort",
            "capabilities": {
                "thinking_kind": "reasoning_effort",
                "provider_extensions": {"reasoning_effort_values": ["low", "high", "max"]},
            },
            "default_params": {"thinking": "high"},
        },
    ).json()
    bad_model = client.post(
        "/api/v2/llm/models",
        json={
            "key": "m-bad-effort",
            "provider_id": provider_id,
            "name": "Bad Effort",
            "model_id": "glm-bad",
            "capabilities": {
                "thinking_kind": "reasoning_effort",
                "provider_extensions": {"reasoning_effort_values": ["low", "high", "max"]},
            },
            "default_params": {"thinking": "medium"},
        },
    ).json()

    adapter = FakeAdapter([ModelResponse(content="ok"), ModelResponse(content="ok")])
    monkeypatch.setattr(runtime_module, "get_adapter", lambda protocol: adapter)

    none_resp = client.post(f"/api/v2/llm/models/{none_model['id']}/capability-test", json={})
    assert none_resp.status_code == 200 and none_resp.json()["ok"] is True
    assert adapter.calls[-1].thinking is None

    effort_resp = client.post(f"/api/v2/llm/models/{effort_model['id']}/capability-test", json={})
    assert effort_resp.status_code == 200 and effort_resp.json()["ok"] is True
    assert adapter.calls[-1].thinking == "high"

    bad_resp = client.post(f"/api/v2/llm/models/{bad_model['id']}/capability-test", json={})
    assert bad_resp.status_code == 200
    assert bad_resp.json()["ok"] is False
    assert bad_resp.json()["error_type"] == "capability_error"
    assert len(adapter.calls) == 2


def test_agent_profile_api_permissions_crud_versions_and_preview(api_env):
    client = api_env["client"]
    app = api_env["app"]
    from services.api.app import get_current_user

    # 准备模型
    created = client.post(
        "/api/v2/llm/providers",
        json={"key": "p-ag", "name": "P", "base_url": "https://api.openai.com/v1", "api_key": "sk-agents"},
    )
    provider_id = created.json()["id"]
    m1 = client.post(
        "/api/v2/llm/models",
        json={"key": "m-a", "provider_id": provider_id, "name": "M1", "model_id": "model-a", "capabilities": {"supports_tool_calling": True}},
    ).json()
    m2 = client.post(
        "/api/v2/llm/models",
        json={"key": "m-b", "provider_id": provider_id, "name": "M2", "model_id": "model-b", "capabilities": {"supports_tool_calling": True}},
    ).json()

    app.dependency_overrides[get_current_user] = lambda: NORMAL_USER
    assert client.get("/api/v2/llm/agents").status_code == 403
    assert client.get("/api/v2/llm/profiles").status_code == 403
    assert client.get("/api/v2/llm/tools").status_code == 403
    app.dependency_overrides[get_current_user] = lambda: ADMIN_USER

    tools = client.get("/api/v2/llm/tools").json()
    assert tools["total"] >= 13
    assert any(t["name"] == "read_file" for t in tools["items"])

    profile_resp = client.post(
        "/api/v2/llm/profiles",
        json={
            "key": "p-api",
            "name": "API Profile",
            "primary_model_id": m1["id"],
            "fallback_model_id": m2["id"],
            "params": {"temperature": 0.3},
            "budget": {"CNY": 5},
        },
    )
    assert profile_resp.status_code == 201, profile_resp.text
    profile_id = profile_resp.json()["id"]
    bad_profile = client.post(
        "/api/v2/llm/profiles",
        json={
            "key": "p-bad",
            "name": "Bad",
            "primary_model_id": m1["id"],
            "params": {"base_url": "https://evil"},
        },
    )
    assert bad_profile.status_code == 400
    assert bad_profile.json()["detail"]["error"]["code"] == "invalid_override"

    agent_resp = client.post(
        "/api/v2/llm/agents",
        json={
            "key": "a-api",
            "name": "API Agent",
            "system_prompt": "v1 system",
            "profile_id": profile_id,
            "tools": ["read_file"],
            "allowed_override_fields": ["temperature"],
        },
    )
    assert agent_resp.status_code == 201, agent_resp.text
    agent_id = agent_resp.json()["id"]
    assert agent_resp.json()["version"] == 1

    dup = client.post(
        "/api/v2/llm/agents",
        json={"key": "a-api", "name": "Dup", "profile_id": profile_id},
    )
    assert dup.status_code == 409
    unknown = client.post(
        "/api/v2/llm/agents",
        json={"key": "a-unknown", "name": "Bad", "tools": ["get_project_info"]},
    )
    assert unknown.status_code == 400
    assert unknown.json()["detail"]["error"]["code"] == "INVALID_TOOL"
    assert "get_project_info" in unknown.text

    updated = client.put(
        f"/api/v2/llm/agents/{agent_id}",
        json={"system_prompt": "v2 system", "change_summary": "update v2"},
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    versions = client.get(f"/api/v2/llm/agents/{agent_id}/versions").json()
    assert versions["total"] == 2
    assert versions["items"][1]["full_snapshot_json"]["system_prompt"] == "v2 system"
    assert versions["items"][1]["diff_json"]["changed"]["system_prompt"]["to"] == "v2 system"
    rolled = client.post(f"/api/v2/llm/agents/{agent_id}/rollback", json={"version": 1})
    assert rolled.status_code == 200
    assert rolled.json()["version"] == 3
    assert rolled.json()["system_prompt"] == "v1 system"
    versions_after = client.get(f"/api/v2/llm/agents/{agent_id}/versions").json()
    assert versions_after["total"] == 3

    preview = client.get(f"/api/v2/llm/agents/{agent_id}/preview")
    assert preview.status_code == 200, preview.text
    preview_body = preview.json()
    assert preview_body["effective_params"]["model_id"] == "model-a"
    assert preview_body["tools"] == ["read_file"]

    deleted = client.delete(f"/api/v2/llm/agents/{agent_id}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None
    by_key = client.get("/api/v2/llm/agents/by-key/a-api/versions").json()
    assert by_key["total"] == 3


def test_preview_assembled_modes_no_side_effects_and_redaction(api_env):
    client = api_env["client"]
    app = api_env["app"]
    from services.api.app import get_current_user

    app.dependency_overrides[get_current_user] = lambda: ADMIN_USER
    provider_id = client.post(
        "/api/v2/llm/providers",
        json={"key": "p-prev", "name": "P", "base_url": "https://api.openai.com/v1", "api_key": "sk-prev-secret"},
    ).json()["id"]
    model_id = client.post(
        "/api/v2/llm/models",
        json={"key": "m-prev", "provider_id": provider_id, "name": "M", "model_id": "model-prev", "capabilities": {"supports_tool_calling": True}},
    ).json()["id"]
    profile_id = client.post(
        "/api/v2/llm/profiles",
        json={"key": "p-prev-prof", "name": "Prof", "primary_model_id": model_id},
    ).json()["id"]
    agent = client.post(
        "/api/v2/llm/agents",
        json={
            "key": "a-prev", "name": "Agent", "role": "primary_analysis",
            "system_prompt": "分析提示词", "profile_id": profile_id,
            "tools": ["read_file", "search_code"],
            "context_config": {"response_language": "zh-CN", "prompt_snippets": ["evidence_first"]},
            "run_params": {"default": {"max_rounds": 20}},
        },
    ).json()
    agent_id = agent["id"]

    # 配置解析预览保留且区分
    cfg_resp = client.get(f"/api/v2/llm/agents/{agent_id}/preview")
    assert cfg_resp.status_code == 200, cfg_resp.text
    cfg = cfg_resp.json()
    assert cfg["mode"] == "config" and cfg["effective_params"]["model_id"] == "model-prev"

    # 脱敏样例沙盒
    before_agents = len(client.get("/api/v2/llm/agents").json()["items"])
    assembled = client.get(f"/api/v2/llm/agents/{agent_id}/preview?mode=assembled&source=sample")
    assert assembled.status_code == 200, assembled.text
    body = assembled.json()
    assert body["mode"] == "assembled" and body["source"] == "sample"
    assert body["system"].startswith("你是 ReqRadar")
    assert "分析提示词" in body["system"] and "read_file" in body["system"]
    assert "搜索" not in body["system"] or "read_file" in body["system"]
    assert body["messages"][0]["role"] == "system"
    assert "sk-sample-secret" not in assembled.text and "***" in body["messages"][-1]["content"]
    assert body["prompt_hash"] and body["token_estimate"] > 0
    assert body["effective_budget"]["max_rounds"] == 20
    assert body["effective_tools"] == ["read_file", "search_code"]
    assert body["assembler_version"] == "a1" and body["redacted"] is True and body["side_effects"] is False

    # 粘贴文本沙盒
    pasted = client.get(
        f"/api/v2/llm/agents/{agent_id}/preview",
        params={"mode": "assembled", "source": "paste", "pasted_text": "粘贴需求内容 sk-paste-secret"},
    ).json()
    assert "粘贴需求内容" in pasted["messages"][-1]["content"]
    assert "sk-paste-secret" not in pasted["messages"][-1]["content"]

    # 只读 Session 快照（不存在返回 404；不产生写入）
    missing = client.get(
        f"/api/v2/llm/agents/{agent_id}/preview",
        params={"mode": "assembled", "source": "session", "session_id": str(uuid.uuid4())},
    )
    assert missing.status_code == 404
    assert len(client.get("/api/v2/llm/agents").json()["items"]) == before_agents


def test_default_seed_idempotent_via_env_seed_api(api_env):
    import asyncio

    from reqradar.llm.env_seed import seed_default_llm_config_async

    async def _seed_twice():
        first = await seed_default_llm_config_async(api_env["factory"])
        second = await seed_default_llm_config_async(api_env["factory"])
        return first, second

    first, second = asyncio.run(_seed_twice())
    assert first["seeded"] is True
    assert second["seeded"] is False
    agents = api_env["client"].get("/api/v2/llm/agents").json()
    assert agents["total"] == 1
    assert agents["items"][0]["key"] == "default"
    profiles = api_env["client"].get("/api/v2/llm/profiles").json()
    assert profiles["total"] == 1


def _seed_observability_data(api_env):
    import asyncio
    from datetime import UTC, datetime, timedelta

    from reqradar.llm import records
    from reqradar.llm.contracts import ExecutionContext

    factory = api_env["factory"]
    project_a = uuid.uuid4()
    project_b = uuid.uuid4()
    now = datetime.now(UTC)

    async def _seed():
        async with factory() as session:
            run_ids = {}
            for key, project_id, agent_key, task_type, created, status in [
                ("r1", project_a, "agent-a", "requirement_analysis", now - timedelta(hours=2), "succeeded"),
                ("r2", project_b, "agent-b", "report_generation", now - timedelta(hours=1), "failed"),
            ]:
                run_id = uuid.uuid4()
                ctx = ExecutionContext(
                    run_id=str(run_id),
                    task_type=task_type,
                    project_id=str(project_id),
                    session_id=str(uuid.uuid4()) if key == "r1" else None,
                    agent_key=agent_key,
                    agent_version=1,
                    profile_version=2,
                    triggered_by="tester",
                )
                snap = await records.write_snapshot(
                    session,
                    snapshot_type="run",
                    run_id=run_id,
                    model_config_hash="h" * 64,
                    effective_params={"temperature": 0.2},
                )
                run = await records.create_run_record(
                    session,
                    ctx,
                    run_id=run_id,
                    run_snapshot_id=snap.snapshot_id,
                    triggered_by="tester",
                )
                run.created_at = created
                run.started_at = created
                run.status = status
                if status == "failed":
                    run.failure_reason = "auth_error"
                    run.error_code = "auth_error"
                run_ids[key] = run_id
                await session.flush()
            calls_spec = [
                ("c1", "r1", project_a, "agent-a", "m-primary", "m-primary", "success", None,
                 {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
                 "CNY", 0.12, "estimated", now - timedelta(hours=2)),
                ("c2", "r2", project_b, "agent-b", "m-other", "m-other", "error", "auth_error",
                 {"input_tokens": 10, "output_tokens": 0, "total_tokens": 10},
                 "USD", 0.05, "provider_reported", now - timedelta(hours=1)),
                ("c3", "r1", project_a, "agent-a", "=1+1", "=1+1", "success", None,
                 {"input_tokens": 5, "output_tokens": 5, "total_tokens": 10},
                 None, None, "estimated", now - timedelta(minutes=30)),
            ]
            for key, run_key, _project_id, agent_key, requested, actual, status, error_type, usage, currency, total_cost, cost_source, created_at in calls_spec:
                snap = await records.write_call_snapshot(
                    session,
                    run_id=run_ids[run_key],
                    model_config_hash=f"h{key}",
                    effective_params={"model_id": actual, "temperature": 0.2},
                )
                await records.write_call_record(
                    session,
                    run_id=run_ids[run_key],
                    task_type="report_generation" if run_key == "r2" else "requirement_analysis",
                    call_snapshot_id=snap.snapshot_id,
                    requested_model_id=requested,
                    actual_model_id=actual,
                    agent_key=agent_key,
                    agent_version=1,
                    profile_version=2,
                    status=status,
                    error_type=error_type,
                    error_code=error_type,
                    usage=usage,
                    io_meta={"input_chars": 42, "output_chars": 10, "input_hash": "a" * 64, "output_hash": "b" * 64, "input_redacted": False, "output_redacted": False},
                    currency=currency,
                    total_cost=total_cost,
                    cost_source=cost_source,
                    created_at=created_at,
                    finished_at=created_at,
                )
            for run_id in run_ids.values():
                await records.refresh_run_aggregates(session, run_id)
            await session.commit()
            return {
                "project_a": str(project_a),
                "project_b": str(project_b),
                "run_ids": {k: str(v) for k, v in run_ids.items()},
            }

    return asyncio.run(_seed())


def test_observability_query_cost_aggregation_export_and_permissions(api_env):
    client = api_env["client"]
    app = api_env["app"]
    from services.api.app import get_current_user

    seed = _seed_observability_data(api_env)

    app.dependency_overrides[get_current_user] = lambda: NORMAL_USER
    assert client.get("/api/v2/llm/calls").status_code == 403
    assert client.get("/api/v2/llm/cost/summary").status_code == 403
    assert client.get("/api/v2/llm/calls/export").status_code == 403
    app.dependency_overrides[get_current_user] = lambda: ADMIN_USER

    all_calls = client.get("/api/v2/llm/calls").json()
    assert all_calls["total"] == 3
    assert len(all_calls["items"]) == 3
    assert all("usage" in item and "io_meta" in item for item in all_calls["items"])
    assert all("snapshot_ref" in item for item in all_calls["items"])

    filtered = client.get(
        "/api/v2/llm/calls",
        params={"model": "m-primary", "status": "success", "project_id": seed["project_a"]},
    ).json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["requested_model_id"] == "m-primary"

    by_agent = client.get("/api/v2/llm/calls", params={"agent_key": "agent-b"}).json()
    assert by_agent["total"] == 1
    assert by_agent["items"][0]["task_type"] == "report_generation"

    by_task = client.get("/api/v2/llm/calls", params={"task_type": "requirement_analysis"}).json()
    assert by_task["total"] == 2

    paginated = client.get("/api/v2/llm/calls", params={"limit": 1, "offset": 1}).json()
    assert paginated["total"] == 3 and len(paginated["items"]) == 1

    time_filtered = client.get(
        "/api/v2/llm/calls",
        params={"start_time": "2000-01-01T00:00:00Z", "end_time": "2999-01-01T00:00:00Z"},
    ).json()
    assert time_filtered["total"] == 3

    cost = client.get("/api/v2/llm/cost/summary").json()
    assert cost["buckets"]["CNY"]["estimated"] == pytest.approx(0.12)
    assert cost["buckets"]["USD"]["provider_reported"] == pytest.approx(0.05)
    assert cost["unpriced_call_count"] == 1
    assert "total" not in cost["buckets"]
    assert len(cost["by_project"]) == 2
    assert len(cost["by_agent"]) == 2
    report_project = next(
        row for row in cost["by_project"] if row["project_id"] == seed["project_b"]
    )
    report_agent = next(row for row in cost["by_agent"] if row["agent_key"] == "agent-b")
    assert report_project["cost_total"]["USD"]["provider_reported"] == pytest.approx(0.05)
    assert report_agent["cost_total"]["USD"]["provider_reported"] == pytest.approx(0.05)
    # 多币种不直接相加：没有混合币种总额字段
    assert "total_cost" not in cost
    cost_by_project = client.get(
        "/api/v2/llm/cost/summary", params={"project_id": seed["project_a"]}
    ).json()
    assert cost_by_project["buckets"]["CNY"]["estimated"] == pytest.approx(0.12)
    assert "USD" not in cost_by_project["buckets"]
    assert cost_by_project["unpriced_call_count"] == 1

    detail = client.get(f"/api/v2/llm/runs/{seed['run_ids']['r1']}").json()
    assert detail["run"]["run_id"] == seed["run_ids"]["r1"]
    assert len(detail["calls"]) == 2
    assert len(detail["association_chain"]) == 2
    assert detail["snapshot_ref"]["snapshot_id"]

    export = client.get("/api/v2/llm/calls/export", params={"project_id": seed["project_a"]})
    assert export.status_code == 200
    assert "text/csv" in export.headers["content-type"]
    csv_text = export.text
    assert "call_id,run_id,task_type" in csv_text
    assert "m-primary" in csv_text
    # CSV 公式注入转义
    assert "'=1+1" in csv_text
    assert "sk-" not in csv_text
    assert "sk-secret" not in csv_text
    assert "input_chars" in csv_text
    # 审计记录
    import asyncio

    async def _audits():
        async with api_env["factory"]() as session:
            return (await session.execute(select(OperationAuditLog))).scalars().all()

    audits = asyncio.run(_audits())
    assert any(a.action == "llm_calls.export" for a in audits)

    run_export = client.get("/api/v2/llm/runs/export", params={"project_id": seed["project_a"]})
    assert run_export.status_code == 200
    assert "run_id,session_id,task_type" in run_export.text
    assert seed["run_ids"]["r1"] in run_export.text
    audits = asyncio.run(_audits())
    assert any(a.action == "llm_runs.export" for a in audits)

    # 错误码
    for params in (
        {"task_type": "bad_task"},
        {"status": "bad_status"},
        {"project_id": "not-a-uuid"},
        {"start_time": "not-time"},
        {"start_time": "2026-02-01T00:00:00Z", "end_time": "2026-01-01T00:00:00Z"},
    ):
        bad = client.get("/api/v2/llm/calls", params=params)
        assert bad.status_code == 400
        assert bad.json()["detail"]["error"]["code"] == "INVALID_FILTER"
    bad_export = client.get("/api/v2/llm/calls/export", params={"status": "bad"})
    assert bad_export.status_code == 400
    assert bad_export.json()["detail"]["error"]["code"] == "INVALID_FILTER"
    missing_run = client.get(f"/api/v2/llm/runs/{uuid.uuid4()}")
    assert missing_run.status_code == 404


def test_session_execution_trace_endpoint_respects_project_permission(api_env, monkeypatch):
    client = api_env["client"]
    app = api_env["app"]
    import asyncio

    from reqradar.llm import records
    from reqradar.llm.contracts import ExecutionContext
    from services.api.app import get_current_user

    session_id = uuid.uuid4()
    project_id = NORMAL_USER["project_scope"][0]

    async def _seed():
        async with api_env["factory"]() as session:
            run_id = uuid.uuid4()
            ctx = ExecutionContext(
                run_id=str(run_id),
                task_type="requirement_analysis",
                project_id=project_id,
                session_id=str(session_id),
                agent_key="default",
            )
            snap = await records.write_snapshot(
                session, snapshot_type="run", run_id=run_id, model_config_hash="h" * 64
            )
            await records.create_run_record(session, ctx, run_id=run_id, run_snapshot_id=snap.snapshot_id)
            csnap = await records.write_call_snapshot(
                session, run_id=run_id, model_config_hash="c" * 64
            )
            await records.write_call_record(
                session,
                run_id=run_id,
                task_type="requirement_analysis",
                call_snapshot_id=csnap.snapshot_id,
                requested_model_id="m1",
                actual_model_id="m1",
                step_index=1,
                usage={"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
            )
            await records.refresh_run_aggregates(session, run_id, commit=True)
            return str(run_id)

    run_id = asyncio.run(_seed())
    from services.api import analysis_proxy

    async def _fake_lookup(kind, rid):
        return {"session_id": str(rid), "project_id": project_id}

    monkeypatch.setattr(analysis_proxy, "_lookup", _fake_lookup)
    # 普通项目成员（有项目权限）可读只读追踪
    app.dependency_overrides[get_current_user] = lambda: NORMAL_USER
    resp = client.get(f"/api/v2/sessions/{session_id}/runs")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 1
    assert body["runs"][0]["run_id"] == run_id
    assert body["runs"][0]["calls"][0]["call_snapshot_id"]
    assert body["runs"][0]["snapshot_ref"]["snapshot_id"]
    # 无权限用户 403
    other_user = {**NORMAL_USER, "project_scope": ["22222222-2222-2222-2222-222222222222"], "project_roles": {"22222222-2222-2222-2222-222222222222": "pm"}}
    app.dependency_overrides[get_current_user] = lambda: other_user
    assert client.get(f"/api/v2/sessions/{session_id}/runs").status_code == 403


def test_settings_bridge_encrypts_key_and_never_writes_plaintext(api_env):
    client = api_env["client"]
    # 确保默认 Provider/Model 存在（由设置桥接创建）
    resp = client.put(
        "/api/v2/settings",
        json={
            "llm": {
                "provider": "custom",
                "model": "bridge-model",
                "base_url": "https://api.openai.com/v1",
                "api_key": "sk-bridge-secret-4321",
                "temperature": 0.2,
                "max_tokens": 2048,
            }
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["llm"]["model"] == "bridge-model"
    assert body["llm"]["base_url"] == "https://api.openai.com/v1"
    assert body["llm"]["api_key_configured"] is True
    assert body["llm"]["api_key_source"] == "provider"
    assert "sk-bridge-secret" not in resp.text
    api_env["service_client"].reload_llm_config.assert_awaited()
    import asyncio

    async def _db():
        async with api_env["factory"]() as session:
            configs = (await session.execute(select(SystemConfig))).scalars().all()
            provider = (
                await session.execute(select(LLMProvider).where(LLMProvider.key == "default"))
            ).scalar_one()
            model = (
                await session.execute(select(LLMModel).where(LLMModel.key == "default-chat"))
            ).scalar_one()
            return configs, provider, model

    configs, provider, model = asyncio.run(_db())
    assert all("sk-bridge-secret" not in str(c.config_value) for c in configs)
    assert not any("api_key" in c.config_key for c in configs)
    assert provider.base_url == "https://api.openai.com/v1"
    assert provider.api_key_last4 == "4321"
    assert json.loads(decrypt_secret(provider.credentials_encrypted, _key(1))) == {
        "api_key": "sk-bridge-secret-4321"
    }
    assert model.model_id == "bridge-model"
    assert model.default_params.get("max_tokens") is None or model.default_params.get("max_output_tokens") == 2048
    assert model.default_params["max_output_tokens"] == 2048

    # 主密钥缺失时保存含 Key 配置失败且不写入明文
    import os

    old = os.environ.pop("LLM_CREDENTIAL_MASTER_KEY", None)
    try:
        failed = client.put(
            "/api/v2/settings",
            json={
                "llm": {
                    "provider": "custom",
                    "model": "bridge-model-2",
                    "base_url": "https://api.openai.com/v2",
                    "api_key": "sk-must-not-save",
                }
            },
        )
        assert failed.status_code == 400
        assert "sk-must-not-save" not in failed.text
    finally:
        if old is not None:
            os.environ["LLM_CREDENTIAL_MASTER_KEY"] = old
