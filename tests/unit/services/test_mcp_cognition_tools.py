"""Project Cognition V2 T4.x MCP 认知工具测试。"""

from __future__ import annotations

import uuid

import pytest

from services.integration.mcp_audit import AuditLog
from services.integration.mcp_identity import reset_mcp_context, set_mcp_context
from services.integration.mcp_keys import KeyManager
from tests.unit.services.test_mcp_identity import (
    PROJECT_A,
    USER_A,
    FakeServiceClient,
    _key,
)


class FakeMCP:
    def __init__(self) -> None:
        self.tools: dict[str, object] = {}

    def tool(self):
        def decorator(fn):
            self.tools[fn.__name__] = fn
            return fn

        return decorator


def _register(fake_client=None, db_factory=None):
    from services.integration.mcp_tools import register_tools

    mcp = FakeMCP()
    audit = AuditLog()
    client = fake_client or FakeServiceClient()
    register_tools(mcp, client, audit, KeyManager(), db_session_factory=db_factory)
    return mcp.tools, client, audit


def _ctx(role: str = "dev", scopes: list[str] | None = None):
    key = _key(scopes=scopes or ["read"], role=role, project_id=PROJECT_A)
    return set_mcp_context(key, "req-cog")


@pytest.mark.asyncio
async def test_get_project_cognition_summary_and_dimension_filter():
    tools, client, _ = _register()
    tokens = _ctx()
    try:
        summary = await tools["get_project_cognition"]()
        assert summary["project_id"] == PROJECT_A
        assert summary["level"] == "summary"
        assert "dimensions" not in summary
        assert "attention" in summary
        assert "attention_count" in summary
        assert summary["dimensions_ready"] == 2

        summary_dim = await tools["get_project_cognition"](
            level="summary", dimension="governance"
        )
        assert len(summary_dim["dimensions"]) == 1
        assert summary_dim["dimensions"][0]["key"] == "governance"
        assert "key_items" not in summary_dim

        overview = await tools["get_project_cognition"](
            level="overview", dimension="governance"
        )
        assert overview["level"] == "overview"
        assert len(overview["dimensions"]) == 1
        assert overview["dimensions"][0]["key"] == "governance"
        # 维度过滤后 dimensions_ready 仍为全局值，不按过滤后的单维度重新计数
        assert overview["dimensions_ready"] == 2
        assert "key_items" in overview
        assert any(call[0] == "cognition" for call in client.calls)

        bad = await tools["get_project_cognition"](level="bad")
        assert bad["error"]["code"] == "INVALID_ARGUMENTS"
    finally:
        reset_mcp_context(tokens)


@pytest.mark.asyncio
async def test_get_module_context_returns_business_module_and_code_refs():
    class ModuleClient(FakeServiceClient):
        async def list_knowledge(self, principal, project_id, *, params=None):
            self.calls.append(("list", project_id, params, principal))
            return {
                "items": [
                    {
                        "node_id": "mod-1",
                        "project_id": project_id,
                        "type": "ModuleProfile",
                        "title": "auth",
                        "content": "认证与授权",
                        "properties": {
                            "module_name": "auth",
                            "responsibility": "认证与授权",
                            "module_kind": "business",
                            "boundary": "不负责用户资料",
                            "inputs": ["凭证"],
                            "outputs": ["令牌"],
                            "related_requirements": ["REQ-001"],
                        },
                        "source": {
                            "origin": "user",
                            "code_refs": [
                                {
                                    "source_id": f"repo:{project_id}",
                                    "file_path": "src/auth",
                                    "symbol_kind": "directory",
                                }
                            ],
                        },
                        "freshness": "active",
                    },
                    {
                        "node_id": "dir-1",
                        "project_id": project_id,
                        "type": "ModuleProfile",
                        "title": "auth_dir",
                        "properties": {
                            "module_name": "auth",
                            "responsibility": "目录",
                            "module_kind": "code_directory",
                        },
                        "source": {},
                    },
                ]
            }

    tools, _, _ = _register(ModuleClient())
    tokens = _ctx()
    try:
        result = await tools["get_module_context"](module="auth")
        assert result["found"] is True
        assert result["module"]["node_id"] == "mod-1"
        assert result["module"]["module_name"] == "auth"
        assert result["module"]["boundary"] == "不负责用户资料"
        assert result["module"]["related_requirements"] == ["REQ-001"]
        assert result["module"]["code_refs"][0]["file_path"] == "src/auth"
        assert "related_knowledge" in result
        missing = await tools["get_module_context"](module="not_exist")
        assert missing["found"] is False
    finally:
        reset_mcp_context(tokens)


@pytest.mark.asyncio
async def test_get_task_context_returns_structured_sections_and_unknown():
    tools, client, _ = _register()
    tokens = _ctx()
    try:
        result = await tools["get_task_context"](
            task="实现邮箱登录",
            files=["auth.py"],
            modules=["auth"],
            budget_tokens=1200,
        )
        assert result["project_id"] == PROJECT_A
        assert result["task"] == "实现邮箱登录"
        assert "project_cognition" in result
        for key in (
            "modules",
            "requirements",
            "rules",
            "design_intents",
            "solutions",
            "pitfalls",
            "code_snippets",
            "code_modules",
            "evidence",
            "freshness",
            "unknown",
        ):
            assert key in result
        assert isinstance(result["unknown"], list)
        assert result["unknown"]  # 假数据里无 ModuleProfile/Requirement 匹配
        assert client.calls
    finally:
        reset_mcp_context(tokens)


@pytest.mark.asyncio
async def test_get_task_context_queries_dev_assets_and_surfaces_warnings():
    class DevAssetClient(FakeServiceClient):
        async def get_project_cognition(
            self, principal, project_id, *, level="summary", dimension=None
        ):
            data = await super().get_project_cognition(
                principal, project_id, level=level, dimension=dimension
            )
            data = dict(data)
            data["by_type"] = {
                **dict(data.get("by_type") or {}),
                "DesignIntent": 1,
                "Solution": 1,
                "Pitfall": 1,
                "CodeSnippet": 1,
            }
            return data

        async def query_knowledge(self, project_id, query, **kwargs):
            types = kwargs.get("knowledge_types") or []
            self.calls.append(("query", project_id, types, query))
            if types == ["DesignIntent"]:
                return {
                    "fused": [
                        {
                            "node_id": "di-1",
                            "title": "限价快照冻结",
                            "node_type": "DesignIntent",
                            "content": "准备金快照在内",
                            "score_kind": "vector",
                            "properties": {
                                "rationale": "避免实时调价",
                                "trade_offs": "快照可能过期",
                                "references": "models/limit.py; services/limit_rule.py",
                            },
                        }
                    ]
                }
            if types == ["Solution"]:
                return {
                    "fused": [
                        {
                            "node_id": "sol-1",
                            "title": "快照落表方案",
                            "node_type": "Solution",
                            "content": "落 MedicalLimitSnapshot",
                            "score_kind": "vector",
                            "properties": {"approach": "prepare 时幂等落库", "version": "v1"},
                        }
                    ]
                }
            if types == ["Pitfall"]:
                return {
                    "fused": [
                        {
                            "node_id": "pit-1",
                            "title": "挂号费限价回写踩坑",
                            "node_type": "Pitfall",
                            "content": "B 通道回写预约 amount",
                            "score_kind": "vector",
                            "properties": {
                                "symptom": "金额不一致",
                                "root_cause": "未回写",
                                "solution": "按快照回写",
                            },
                        }
                    ]
                }
            if types == ["CodeSnippet"]:
                return {
                    "fused": [
                        {
                            "node_id": "cs-1",
                            "title": "LimitPriceService",
                            "node_type": "CodeSnippet",
                            "content": "服务",
                            "score_kind": "vector",
                            "properties": {"file_path": "services/limit.py"},
                        }
                    ]
                }
            return {"fused": []}

    tools, client, _ = _register(DevAssetClient())
    tokens = _ctx()
    try:
        result = await tools["get_task_context"](
            task="医保挂号费限价 11815 回写",
            files=["not/exist.py"],
            budget_tokens=16000,
        )
        assert result["design_intents"][0]["id"] == "di-1"
        assert result["solutions"][0]["id"] == "sol-1"
        assert result["pitfalls"][0]["id"] == "pit-1"
        assert result["design_intents"][0]["references"] == [
            "models/limit.py",
            "services/limit_rule.py",
        ]
        warnings = result.get("warnings") or []
        assert any("files_not_matched" in str(w) for w in warnings)
        assert any("budget_tokens_capped" in str(w) for w in warnings)
        for key in ("design_intents", "solutions", "pitfalls"):
            assert key not in result["unknown"]
    finally:
        reset_mcp_context(tokens)


@pytest.mark.asyncio
async def test_get_task_context_includes_budgeted_code_modules(monkeypatch):
    from services.integration import mcp_project_data
    from services.integration.mcp_format import json_size

    captured: dict[str, object] = {}

    def fake_search(factory, project_id, query, *, limit=10):
        captured["query"] = query
        captured["limit"] = limit
        items = []
        for idx in range(10):
            items.append(
                {
                    "code_module_id": f"m-{idx}",
                    "module_type": "class",
                    "qualified_name": f"billing.Service{idx}",
                    "short_name": f"Service{idx}",
                    "file_path": f"repo/billing/service_{idx}.py",
                    "line_start": idx + 1,
                    "line_end": idx + 10,
                    "signature": "def " + "x" * 400,
                    "docstring": "说明" * 200,
                    "score": 10.0 - idx,
                    "dependencies": [
                        {
                            "direction": "outgoing",
                            "dep_type": "call",
                            "qualified_name": f"billing.Dep{idx}_{d}",
                            "file_path": f"repo/billing/dep_{idx}_{d}.py",
                        }
                        for d in range(4)
                    ],
                }
            )
        return {
            "items": items,
            "query_terms": ["Service"],
            "candidate_count": 1200,
            "truncated": True,
            "dependencies_truncated": True,
        }

    monkeypatch.setattr(mcp_project_data, "search_code_modules", fake_search)
    tools, _client, _ = _register(db_factory=object())
    tokens = _ctx()
    try:
        result = await tools["get_task_context"](
            task="实现医保限价",
            files=["billing/service_1.py"],
            modules=["billing"],
            budget_tokens=1200,
            detail_level="standard",
        )
        assert isinstance(captured["query"], str)
        assert "billing/service_1.py" in captured["query"]
        assert "billing" in captured["query"]
        assert result["code_modules"]
        assert json_size(result) <= 4800
        warnings = result.get("warnings") or []
        assert any("code_module_candidates_truncated" in str(w) for w in warnings)
        assert any("code_module_dependencies_truncated" in str(w) for w in warnings)

        summary = await tools["get_task_context"](
            task="实现医保限价",
            budget_tokens=1200,
            detail_level="summary",
        )
        assert summary["code_modules"]
        first_summary = summary["code_modules"][0]
        assert set(first_summary) <= {
            "code_module_id",
            "qualified_name",
            "file_path",
            "score",
        }
        assert "signature" not in first_summary
        assert "dependencies" not in first_summary
    finally:
        reset_mcp_context(tokens)


@pytest.mark.asyncio
async def test_get_knowledge_context_center_includes_evidence_and_code_refs():
    class RichNodeClient(FakeServiceClient):
        async def get_knowledge_node(self, principal, node_id):
            return {
                "node_id": node_id,
                "project_id": PROJECT_A,
                "type": "CodeSnippet",
                "title": "登录校验",
                "content": "代码",
                "properties": {"name": "login", "type": "function", "responsibility": "登录", "file_path": "auth.py"},
                "status": "approved",
                "freshness": "active",
                "version": 2,
                "source": {
                    "origin": "user",
                    "evidence": [
                        {
                            "evidence_id": "ev-1",
                            "kind": "session_evidence",
                            "source_uri": "auth.py",
                            "excerpt": "x" * 300,
                            "observed_at": "2026-12-23T00:00:00+00:00",
                            "session_id": "s-1",
                        }
                    ],
                    "code_refs": [
                        {
                            "source_id": f"repo:{PROJECT_A}",
                            "repo_revision": "abc123",
                            "file_path": "auth.py",
                            "symbol_kind": "function",
                            "qualified_name": "login",
                        }
                    ],
                },
            }

    tools, _, _ = _register(RichNodeClient())
    tokens = _ctx()
    try:
        result = await tools["get_knowledge_context"](node_id="mod-1")
        center = result["center"]
        assert center["evidence"][0]["evidence_id"] == "ev-1"
        assert len(center["evidence"][0]["excerpt"]) == 160
        assert center["code_refs"][0]["file_path"] == "auth.py"
        assert center["code_refs"][0]["symbol_kind"] == "function"
    finally:
        reset_mcp_context(tokens)


@pytest.mark.asyncio
async def test_integration_client_calls_api_internal_cognition(monkeypatch):
    import httpx

    from services.integration.client import ServiceClient
    from services.integration.mcp_identity import build_principal_for_key

    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        return httpx.Response(
            200,
            json={
                "project_id": PROJECT_A,
                "profile_status": "present",
                "index_status": "ready",
                "dimensions": [
                    {"key": "technology", "label": "Technology & Code", "status": "ready"}
                ],
                "dimensions_ready": 1,
                "attention": [],
                "attention_count": 0,
            },
        )

    client = ServiceClient()
    client._api_service_url = "http://api.test"
    client._client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        headers={"X-Internal-API-Key": client._internal_key},
    )
    key = _key(scopes=["read"], role="pm", project_id=PROJECT_A, name="中文密钥")
    principal = build_principal_for_key(key, project_id=PROJECT_A, request_id="req-cog")
    try:
        out = await client.get_project_cognition(principal, PROJECT_A)
    finally:
        await client.close()
    assert out["dimensions"][0]["key"] == "technology"
    assert captured["url"] == (
        f"http://api.test/internal/v2/projects/{PROJECT_A}/cognition"
    )
    headers = captured["headers"]
    assert isinstance(headers, dict)
    assert headers["x-user-id"] == USER_A
    assert headers["x-user-role"] == "pm"
    assert headers["x-user-name"] == "%E4%B8%AD%E6%96%87%E5%AF%86%E9%92%A5"
    assert headers["x-internal-api-key"] == client._internal_key


@pytest.mark.asyncio
async def test_get_project_info_includes_cognition_summary(runtime_pg, seed_project):
    from datetime import UTC, datetime

    from sqlalchemy import update

    from reqradar.kernel.models import Project

    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    pid = await seed_project(factory, name="cog-info")
    async with factory() as session:
        await session.execute(
            update(Project)
            .where(Project.id == uuid.UUID(pid))
            .values(indexed_at=datetime.now(UTC), indexed_revision="abc")
        )
        await session.commit()
    tools, _, _ = _register(db_factory=sync_factory)
    key = _key(scopes=["read"], role="dev", project_id=pid)
    tokens = set_mcp_context(key, "req-info")
    try:
        result = await tools["get_project_info"]()
        assert "cognition" in result
        assert set(result["cognition"]) == {
            "profile_status",
            "index_status",
            "dimensions_ready",
            "attention_count",
        }
        # 统一口径：直接复用 Project Cognition 读模型，而非由 stats 独立重算
        assert result["cognition"]["profile_status"] == "present"
        assert result["cognition"]["dimensions_ready"] == 2
        assert result["cognition"]["attention_count"] == 0
        assert result["cognition"]["index_status"] == result["index_status"]
    finally:
        reset_mcp_context(tokens)
