"""端到端纵向集成（P9）：使用生产 server.app lifespan 与统一 LLM 回调边界，不再手动注入 app.state。"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from reqradar.cognitive_rt.domain.principal import sign_principal
from reqradar.cognitive_rt.domain.models import ArtifactRevision, QualityCheck, Run
from reqradar.cognitive_rt.cognition.tools.registry import ToolRegistry
from reqradar.cognitive_rt.cognition.tools.base import BaseTool, ToolResult


def _headers(project_id: str, *, method="GET", path="/", key=None, user="u-1"):
    h = sign_principal(
        user_id=user, project_id=project_id, roles=["owner"], method=method, path=path,
        idempotency_key=key,
    )
    h["X-Internal-API-Key"] = "dev-internal-key"
    return h


def _report_markdown(template_key: str = "REQUIREMENT_ANALYSIS", template_version: str = "v1") -> str:
    sections = {
        "REQUIREMENT_ANALYSIS": ["结论", "证据", "风险", "待确认问题"],
        "PLAN": ["目标", "步骤", "风险", "验收"],
    }.get(template_key, ["结论", "证据", "风险", "待确认问题"])
    body = "\n\n".join(f"## {name}\n- 内容" for name in sections)
    return (
        "---\n"
        f"template_key: {template_key}\n"
        f"template_version: {template_version}\n"
        "title: 纵向测试报告\n"
        "status: draft\n"
        "evidence_ids: []\n"
        "---\n\n"
        f"# 纵向测试报告\n\n{body}\n"
    )


def _template_pair(messages: list[dict]) -> tuple[str, str]:
    text = json.dumps(messages, ensure_ascii=False)
    key = re.search(r'"template_key"\s*:\s*"([A-Z_]+)"', text)
    version = re.search(r'"template_version"\s*:\s*"([^"]+)"', text)
    return (key.group(1) if key else "REQUIREMENT_ANALYSIS", version.group(1) if version else "v1")


@pytest.fixture
async def stack(runtime_pg, seed_project, monkeypatch):
    from reqradar.cognitive_rt.runtime import llm_callbacks, server as rt_server

    project_id = await seed_project(runtime_pg["async_factory"])
    monkeypatch.setenv("INTERNAL_API_KEY", "dev-internal-key")
    monkeypatch.setenv("PRINCIPAL_SIGNING_KEY", "dev-internal-key")
    monkeypatch.setenv("JWT_SECRET", "vertical-test-jwt-secret-at-least-32-bytes")
    monkeypatch.setenv("LLM_API_KEY", "sk-vertical-test")
    monkeypatch.setenv("LLM_MODEL", "vertical-model")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("LLM_CREDENTIAL_MASTER_KEY", base64.b64encode(b"vertical-master-key-32-bytes-pad!!").decode())
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("KNOWLEDGE_SERVICE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("INGESTION_SERVICE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ANALYSIS_RUN_WORKER_ENABLED", "0")
    monkeypatch.setattr(rt_server, "DATABASE_URL", str(runtime_pg["engine"].url))
    monkeypatch.setattr(rt_server, "INTERNAL_API_KEY", "dev-internal-key")

    handlers: dict[str, object] = {
        "primary": lambda kwargs: {
            "content": json.dumps({
                "schema_version": "v1", "summary": "登录改造结论",
                "conclusions": [{"statement": "需要增加连续失败限制", "evidence_ids": []}],
                "evidence_ids": [], "impact_scope": {"modules": ["auth"]},
                "risks": [{"description": "暴力破解风险"}], "assumptions": [], "open_questions": [], "verification_points": [],
            }, ensure_ascii=False)
        },
        "intent": lambda kwargs: {
            "content": '{"intent":"INCREMENTAL_EXPLORATION","params":{"focus":"auth 模块"},"confidence":0.95}'
        },
        "reply": lambda kwargs: {"content": "已为您创建增量探索。"},
    }

    async def fake_invoke(session_factory, *, task_role, messages, tools=None, agent=None, run=None, **kwargs):
        if task_role == "primary_analysis":
            return handlers["primary"](kwargs)
        if task_role == "report_generation":
            key, version = _template_pair(messages)
            return {"content": _report_markdown(key, version)}
        if task_role == "review_quality":
            return {"content": json.dumps({"status": "PASS", "findings": []})}
        if task_role == "conversation_intent":
            return handlers["intent"](kwargs)
        if task_role == "conversation_reply":
            return handlers["reply"](kwargs)
        return {"content": "{}"}

    monkeypatch.setattr(llm_callbacks, "invoke_task_llm", fake_invoke)
    async with rt_server.lifespan(rt_server.app):
        transport = ASGITransport(app=rt_server.app)
        async with AsyncClient(transport=transport, base_url="http://internal") as client:
            yield rt_server.app, client, project_id, runtime_pg["async_factory"], handlers


async def test_vertical_full_analysis_finalization_and_security(stack):
    app, client, project_id, factory, handlers = stack
    path = "/internal/v2/analysis/sessions"
    created = await client.post(
        path,
        json={
            "project_id": project_id,
            "title": "纵向切片",
            "input_snapshot": {
                "requirement_text": "登录改造",
                "requirement_inputs": [{"kind": "published", "release_id": 2, "selected_chunks": [{"chunk_id": "c1", "content": "v2"}]}],
                "analysis_focus": "登录安全",
                "depth": "deep",
            },
        },
        headers=_headers(project_id, method="POST", path=path, key="sess-v"),
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["session_id"]

    # 未带 principal 的写请求拒绝
    no_principal = await client.post(
        f"/internal/v2/analysis/sessions/{session_id}/runs",
        json={"run_type": "FULL_ANALYSIS"},
        headers={"X-Internal-API-Key": "dev-internal-key"},
    )
    assert no_principal.status_code == 401

    # 跨项目访问拒绝
    other_project = str(uuid.uuid4())
    cross = await client.get(
        f"/internal/v2/analysis/sessions/{session_id}",
        headers=_headers(other_project, path=f"/internal/v2/analysis/sessions/{session_id}"),
    )
    assert cross.status_code == 403

    run_path = f"/internal/v2/analysis/sessions/{session_id}/runs"
    r = await client.post(run_path, json={"run_type": "FULL_ANALYSIS"}, headers=_headers(project_id, method="POST", path=run_path, key="run-v1"))
    assert r.status_code == 201, r.text
    run_id = r.json()["id"]
    assert r.json()["budget"]["max_rounds"] == 30
    assert r.json()["input_snapshot"]["cognition_version"] == 0
    assert "template" in r.json()["profile_snapshot"]

    # 通过生产内部路由执行 FULL_ANALYSIS：primary → run_result → report_generation → 质量门禁 → REPORT Revision
    exec_path = f"/internal/v2/analysis/runs/{run_id}/execute"
    executed = await client.post(exec_path, headers=_headers(project_id, method="POST", path=exec_path))
    assert executed.status_code == 200, executed.text
    assert executed.json()["status"] == "SUCCESS"

    async with factory() as db:
        revs = (await db.execute(select(ArtifactRevision))).scalars().all()
        assert len(revs) == 1
        assert revs[0].template_key == "REQUIREMENT_ANALYSIS" and revs[0].quality_status == "PASS"
        checks = (await db.execute(select(QualityCheck))).scalars().all()
        assert {c.layer for c in checks} == {"DETERMINISTIC", "SEMANTIC"}

    detail_path = f"/internal/v2/analysis/sessions/{session_id}"
    detail = await client.get(detail_path, headers=_headers(project_id, path=detail_path))
    assert detail.status_code == 200
    assert detail.json()["status"] == "REVIEWABLE"
    assert detail.json()["artifacts"] and detail.json()["artifacts"][0]["artifact_type"] == "REPORT"

    # 对话两步调用：增量探索创建 Run，关联 operation_id
    msg_path = f"/internal/v2/analysis/sessions/{session_id}/conversation/messages"
    conv = await client.post(
        msg_path, json={"content": "补充调查 auth 模块"},
        headers=_headers(project_id, method="POST", path=msg_path, key="msg-v1"),
    )
    assert conv.status_code == 201, conv.text
    payload = conv.json()
    assert payload["dispatch"]["executed"] is True
    assert payload["dispatch"]["run_id"]
    assert payload["assistant_message"]["operation_id"] == f"run:{payload['dispatch']['run_id']}"
    # 重复同一幂等键不重复建 Run
    replay = await client.post(
        msg_path, json={"content": "补充调查 auth 模块"},
        headers=_headers(project_id, method="POST", path=msg_path, key="msg-v1"),
    )
    assert replay.status_code == 201 and replay.json().get("replayed") is True
    async with factory() as db:
        runs = (await db.execute(select(Run))).scalars().all()
        assert len(runs) == 2

    # 取消活跃 Run 后触发 Finalization；重复幂等键返回同一 operation_id
    inc_run_id = payload["dispatch"]["run_id"]
    cancel_path = f"/internal/v2/analysis/runs/{inc_run_id}/cancel"
    assert (await client.post(cancel_path, headers=_headers(project_id, method="POST", path=cancel_path))).status_code == 200
    fin_path = f"/internal/v2/analysis/sessions/{session_id}/finalize"
    fin = await client.post(fin_path, json={"reason": "user"}, headers=_headers(project_id, method="POST", path=fin_path, key="fin-v1"))
    assert fin.status_code == 200, fin.text
    assert fin.json()["status"] == "PENDING" and len(fin.json()["stages"]) == 7
    fin_dup = await client.post(fin_path, json={"reason": "user"}, headers=_headers(project_id, method="POST", path=fin_path, key="fin-v1"))
    assert fin_dup.json()["operation_id"] == fin.json()["operation_id"]

    fin_exec_path = f"/internal/v2/analysis/finalizations/{fin.json()['id']}/execute"
    done = await client.post(fin_exec_path, headers=_headers(project_id, method="POST", path=fin_exec_path))
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "SUCCEEDED"

    # 完成后后端只读强制 + 状态一致
    after = await client.get(detail_path, headers=_headers(project_id, path=detail_path))
    body = after.json()
    assert body["status"] == "COMPLETED"
    assert body["conversation"]["status"] == "CLOSED"
    assert all(a["status"] == "FROZEN" for a in body["artifacts"])
    blocked_msg = await client.post(msg_path, json={"content": "完成后还想改"}, headers=_headers(project_id, method="POST", path=msg_path))
    assert blocked_msg.status_code in (403, 409)
    run_blocked = await client.post(run_path, json={"run_type": "PLAN_GENERATION"}, headers=_headers(project_id, method="POST", path=run_path))
    assert run_blocked.status_code in (403, 409)
    # 同幂等键重复触发完成返回同一操作标识
    fin_again = await client.post(fin_path, json={"reason": "user"}, headers=_headers(project_id, method="POST", path=fin_path, key="fin-v1"))
    assert fin_again.status_code == 200 and fin_again.json()["operation_id"] == fin.json()["operation_id"]


async def test_concurrent_create_run_single_active_constraint(stack):
    _app, client, project_id, factory, _handlers = stack
    path = "/internal/v2/analysis/sessions"
    created = await client.post(path, json={"project_id": project_id}, headers=_headers(project_id, method="POST", path=path))
    session_id = created.json()["session_id"]
    run_path = f"/internal/v2/analysis/sessions/{session_id}/runs"
    h = _headers(project_id, method="POST", path=run_path)

    async def create():
        return await client.post(run_path, json={"run_type": "INCREMENTAL_EXPLORATION"}, headers=h)

    results = await asyncio.gather(create(), create())
    statuses = sorted(r.status_code for r in results)
    assert statuses == [201, 409]
    async with factory() as db:
        runs = (await db.execute(select(Run).where(Run.session_id == uuid.UUID(session_id)))).scalars().all()
        assert len(runs) == 1


class _DummyTool(BaseTool):
    name = "read_file"
    description = "read"
    required_permissions = []

    async def execute(self, **kwargs) -> ToolResult:
        return ToolResult(success=True, data="ok")


async def test_tool_registry_effective_allowlist_second_check():
    registry = ToolRegistry(allowed_tools={"read_file"}, user_permissions={"read:code"})
    registry.register(_DummyTool())
    ok = await registry.execute_with_permissions("read_file")
    assert ok.success
    # 越权/未在生效集的工具调用被拒绝
    from reqradar.cognitive_rt.harness.tools import assert_tool_allowed
    from reqradar.cognitive_rt.domain.principal import PrincipalError

    with pytest.raises(PrincipalError) as exc:
        assert_tool_allowed("write_runtime_wiki", ["read_file"])
    assert exc.value.code == "TOOL_NOT_ALLOWED"
    registry2 = ToolRegistry(allowed_tools=set(), user_permissions={"read:code"})
    registry2.register(_DummyTool())
    denied = await registry2.execute_with_permissions("read_file")
    assert denied.success is False and "not allowed" in (denied.error or "")
