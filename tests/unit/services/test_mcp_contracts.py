"""MCP 2.0 契约与可观测性回归测试。"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

from reqradar.kernel.models import MCPAccessKey, MCPToolCall
from services.integration.mcp_audit import AuditLog, sanitize_arguments
from services.integration.mcp_format import (
    budget_with_sections,
    code_module_item,
    compact_batch,
    enforce_budget,
    error_payload,
    json_size,
    project_knowledge_item,
)
from services.integration.mcp_identity import (
    MCPIdentityError,
    reset_mcp_context,
    set_mcp_context,
    tool_allowed_for_key,
    tool_visible_for_key,
)
from services.integration.mcp_keys import KeyManager
from services.integration.mcp_monitor import (
    MetricsSampler,
    build_key_usage,
    build_overview,
    build_search_performance,
    histogram_quantile,
    merge_histograms,
    parse_prom_text,
    quantiles_ms,
)
from services.integration.mcp_registry import TOOL_SPECS, get_tool_catalog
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


class TestToolRegistry:
    def test_expected_dev_tools_registered_with_metadata(self):
        expected = {
            "get_project_info",
            "search_knowledge",
            "list_knowledge",
            "get_knowledge_context",
            "analyze_impact_scope",
            "propose_knowledge",
            "update_knowledge",
            "get_submission",
            "get_knowledge_batch",
            "list_sessions",
            "get_session_detail",
            "get_evidence",
            "read_report",
        }
        assert expected.issubset(TOOL_SPECS)
        for spec in TOOL_SPECS.values():
            assert spec.category
            assert spec.description
            assert spec.scopes
            assert isinstance(spec.to_catalog_dict()["input_schema"], dict)
        catalog = get_tool_catalog()
        assert len(catalog) == len(TOOL_SPECS)
        by_name = {item["name"]: item for item in catalog}
        assert by_name["search_project_knowledge"]["deprecated"] is True
        assert by_name["search_project_knowledge"]["default_visible"] is False
        assert by_name["search_knowledge"]["category_label"] == "检索"

    def test_fail_closed_permissions_and_deprecated_visibility(self, monkeypatch):
        dev_read = _key(scopes=["read"], role="dev")
        dev_write = _key(scopes=["read", "write"], role="dev")
        admin = _key(scopes=["read", "write", "admin"], role="admin")
        pm_write = _key(scopes=["read", "write"], role="pm")

        assert tool_allowed_for_key(dev_read, "search_knowledge") is True
        assert tool_allowed_for_key(dev_read, "search_requirements") is True
        assert tool_allowed_for_key(dev_read, "propose_knowledge") is False
        assert tool_allowed_for_key(dev_write, "propose_knowledge") is True
        assert tool_allowed_for_key(dev_write, "verify_knowledge_node") is False
        assert tool_allowed_for_key(dev_write, "review_knowledge_batch") is False
        assert tool_allowed_for_key(pm_write, "verify_knowledge_node") is True
        assert tool_allowed_for_key(pm_write, "review_knowledge_batch") is False
        assert tool_allowed_for_key(admin, "review_knowledge_batch") is True
        # 未注册工具默认拒绝
        assert tool_allowed_for_key(admin, "unknown_tool") is False

        # 兼容别名默认不出现在 tools/list，但可调用
        assert tool_visible_for_key(dev_read, "search_knowledge") is True
        assert tool_visible_for_key(dev_read, "search_requirements") is False
        monkeypatch.setenv("MCP_EXPOSE_DEPRECATED_TOOLS", "1")
        assert tool_visible_for_key(dev_read, "search_requirements") is True
        assert tool_visible_for_key(dev_read, "review_knowledge_batch") is False

    def test_registered_tool_set_matches_registry(self):
        tools, _, _ = _register()
        assert set(tools) == set(TOOL_SPECS)


class TestOutputContract:
    def test_detail_level_projection(self):
        item = {
            "node_id": "n-1",
            "type": "Requirement",
            "title": "登录需求",
            "content": "很长的需求正文" * 50,
            "requirement_key": "REQ-1:v1",
            "properties": {
                "priority": "P1",
                "module": "auth",
                "external_id": "REQ-1",
                "version": "v1",
            },
            "source": {"origin": "import", "release_id": "1", "source_ref": "reqradar://1"},
            "tags": ["auth"],
            "status": "approved",
            "freshness": "active",
            "version": 2,
        }
        summary = project_knowledge_item(item, "summary")
        assert summary["requirement_key"] == "REQ-1:v1"
        assert summary["external_id"] == "REQ-1"
        assert "content" not in summary
        assert "properties" not in summary
        assert summary["summary"].endswith("…")

        standard = project_knowledge_item(item, "standard")
        assert "content" in standard
        assert "properties" in standard
        assert standard["source"]["origin"] == "import"

        full = project_knowledge_item(item, "full")
        assert full["content"] == item["content"]
        assert full["properties"] == item["properties"]

    def test_budget_truncates_items_with_metadata(self):
        payload = {
            "project_id": "p1",
            "items": [{"id": str(i), "content": "x" * 500} for i in range(20)],
        }
        limited = enforce_budget(payload, max_chars=1000)
        assert len(limited["items"]) < 20
        assert limited["truncated"] is True
        assert limited["budget_truncated"] is True
        assert limited["omitted_count"] == 20 - len(limited["items"])
        assert len(json.dumps(limited, ensure_ascii=False, separators=(",", ":"))) <= 1000

    def test_budget_truncation_returns_next_offset_for_paginated_payload(self):
        payload = {
            "project_id": "p1",
            "items": [{"id": str(i), "content": "x" * 500} for i in range(20)],
            "total": 100,
            "limit": 20,
            "offset": 20,
            "has_more": True,
        }
        limited = enforce_budget(payload, max_chars=1500)
        assert limited["truncated"] is True
        assert limited["budget_truncated"] is True
        assert limited["next_offset"] == 20 + len(limited["items"])
        assert limited["has_more"] is True
        assert limited["omitted_count"] == 20 - len(limited["items"])
        assert len(json.dumps(limited, ensure_ascii=False, separators=(",", ":"))) <= 1500

    def test_budget_shrinks_context_lists_and_code_dependencies(self):
        payload = {
            "project_id": "p1",
            "warnings": [],
            "requirements": [{"id": f"r{i}", "summary": "x" * 300} for i in range(5)],
            "code_snippets": [{"id": "s1", "summary": "y" * 300}],
            "code_modules": [
                {
                    "code_module_id": f"m{i}",
                    "qualified_name": f"Service{i}",
                    "file_path": f"repo/service_{i}.py",
                    "signature": "x" * 300,
                    "docstring": "y" * 300,
                    "dependencies": [
                        {
                            "direction": "call",
                            "qualified_name": f"Dep{i}_{d}",
                            "file_path": f"repo/dep_{i}_{d}.py",
                        }
                        for d in range(4)
                    ],
                }
                for i in range(8)
            ],
        }
        limited = enforce_budget(
            payload,
            max_chars=1800,
            shrink_keys=("code_snippets", "requirements", "code_modules"),
        )
        assert limited["budget_truncated"] is True
        assert limited["truncated"] is True
        assert len(json.dumps(limited, ensure_ascii=False, separators=(",", ":"))) <= 1800
        assert len(limited["code_snippets"]) == 0
        assert limited["code_modules"]

    def test_budget_keeps_top_item_and_truncates_long_full_content(self):
        payload = {
            "project_id": "p1",
            "items": [
                {
                    "id": "n-1",
                    "title": "长正文需求",
                    "content": "x" * 9000,
                }
            ],
            "total": 1,
        }
        limited = enforce_budget(payload, max_chars=4096)
        assert len(limited["items"]) == 1
        assert len(limited["items"][0]["content"]) < 9000
        assert limited["items"][0]["content_truncated"] is True
        assert limited["content_truncated"] is True
        assert limited["budget_truncated"] is True
        assert json_size(limited) <= 4096

    def test_budget_with_sections_metadata_and_exact_chars(self):
        payload = {
            "project_id": "p1",
            "requirements": [
                {"id": f"r{i}", "summary": "z" * 400} for i in range(5)
            ],
        }
        limited = budget_with_sections(
            payload,
            max_chars=1600,
            shrink_keys=("requirements",),
            min_keep={"requirements": 1},
            section_keys=("requirements",),
            truncation_warning="budget truncated",
        )
        assert limited["budget_truncated"] is True
        assert limited["section_counts"]["requirements"]["total"] == 5
        assert limited["section_counts"]["requirements"]["returned"] == len(
            limited["requirements"]
        )
        assert limited["omitted_sections"]["requirements"] == (
            5 - len(limited["requirements"])
        )
        assert limited["budget_used"]["chars"] == json_size(limited)
        assert json_size(limited) <= 1600
        assert any("budget truncated" in str(w) for w in limited["warnings"])

    def test_code_module_item_levels_expand_and_truncate_fields(self):
        raw = {
            "code_module_id": "m1",
            "module_type": "class",
            "qualified_name": "billing.LimitPriceService",
            "short_name": "LimitPriceService",
            "file_path": "billing/limit_service.py",
            "line_start": 10,
            "line_end": 80,
            "signature": "class LimitPriceService: " + "x" * 600,
            "docstring": "说明" * 500,
            "score": 12.5,
            "dependencies": [
                {
                    "direction": "outgoing",
                    "dep_type": "call",
                    "qualified_name": f"billing.Dep{i}",
                    "file_path": f"billing/dep_{i}.py",
                }
                for i in range(8)
            ],
        }
        summary = code_module_item(raw, "summary")
        assert set(summary) == {"code_module_id", "qualified_name", "file_path", "score"}
        standard = code_module_item(raw, "standard")
        assert len(standard["signature"]) <= 241
        assert len(standard["docstring"]) <= 241
        assert len(standard["dependencies"]) == 4
        full = code_module_item(raw, "full")
        assert len(full["signature"]) > 241
        assert len(full["dependencies"]) == 8

    def test_budget_minimal_fallback_keeps_context_contract_keys(self):
        payload = {
            "project_id": "p1",
            "task": "x" * 500,
            "detail_level": "standard",
            "project_cognition": {"attention": ["y" * 400]},
            "requirements": [{"id": f"r{i}", "summary": "z" * 500} for i in range(10)],
            "code_modules": [
                {"code_module_id": f"m{i}", "qualified_name": "Q" * 300, "docstring": "d" * 500}
                for i in range(10)
            ],
            "freshness": {"active_count": 20, "stale_count": 0, "stale_titles": []},
            "unknown": ["solutions"] * 20,
            "warnings": ["w" * 300] * 10,
        }
        limited = enforce_budget(
            payload,
            max_chars=600,
            shrink_keys=("requirements", "code_modules"),
        )
        assert limited["budget_truncated"] is True
        for key in (
            "project_id",
            "task",
            "detail_level",
            "truncated",
            "budget_truncated",
            "unknown",
            "warnings",
            "freshness",
        ):
            assert key in limited
        assert len(json.dumps(limited, ensure_ascii=False, separators=(",", ":"))) <= 600
        assert set(limited["budget_omitted_keys"]) == {"requirements", "code_modules"}

    def test_summary_preview_and_references_normalization(self):
        requirement = {
            "node_id": "req-1",
            "type": "Requirement",
            "title": "限价回写",
            "content_preview": "挂号费限价按快照回写预约金额",
            "properties": {"priority": "P1", "module": "医保"},
        }
        summary = project_knowledge_item(requirement, "summary")
        assert summary["summary"] == "挂号费限价按快照回写预约金额"

        design_intent = {
            "node_id": "di-1",
            "type": "DesignIntent",
            "title": "快照冻结",
            "content": "正文",
            "properties": {
                "rationale": "原因",
                "trade_offs": "取舍",
                "references": "models/limit.py; services/limit.py",
            },
        }
        standard = project_knowledge_item(design_intent, "standard")
        assert standard["references"] == ["models/limit.py", "services/limit.py"]
        assert standard["properties"]["references"] == ["models/limit.py", "services/limit.py"]

    def test_error_payload_unified_shape(self):
        exc = MCPIdentityError("MCP_PROJECT_FORBIDDEN", "项目不匹配", status_code=403)
        payload = error_payload(exc, request_id="req-1")
        assert set(payload["error"]) >= {"code", "message", "hint", "retryable", "request_id"}
        assert payload["error"]["code"] == "MCP_PROJECT_FORBIDDEN"
        assert payload["error"]["retryable"] is False
        assert payload["error"]["request_id"] == "req-1"

    def test_compact_batch_hides_items_in_summary(self):
        batch = {
            "batch_id": "b-1",
            "project_id": "p1",
            "status": "pending_review",
            "summary": "1 item",
            "items": [{"id": "i1", "action": "create", "payload": {"title": "t"}}],
            "conflict_hint": {"has_conflict": False, "details": []},
        }
        summary = compact_batch(batch, "summary")
        assert summary["item_count"] == 1
        assert "items" not in summary
        standard = compact_batch(batch, "standard")
        assert standard["items"][0]["title"] == "t"


class TestDevTools:
    def _search_key(self):
        return _key(scopes=["read", "write"], role="dev")

    async def test_search_presets_and_detail_level(self):
        tools, client, audit = _register()
        tokens = set_mcp_context(self._search_key(), "req-search")
        try:
            result = await tools["search_knowledge"](
                query="术语", preset="requirements", include_history=False, detail_level="full"
            )
            assert result["preset"] == "requirements"
            assert result["items"][0]["content"] == "内容"
            assert result["items"][0]["properties"]["term"] == "术语"
            call = client.calls[-1]
            assert call[1] == PROJECT_A
            assert call[4]["knowledge_types"] == ["Requirement"]
            assert call[4]["freshness"] == "active"
            entry = audit.query(tool_name="search_knowledge")[-1]
            assert entry["detail"]["search_timing_ms"]["hybrid_total"] == 12.5
            assert entry["detail"]["candidates_total"] == 1

            err = await tools["search_knowledge"](
                query="术语", preset="requirements", node_types=["Glossary"]
            )
            assert err["error"]["code"] == "INVALID_ARGUMENTS"
        finally:
            reset_mcp_context(tokens)

    async def test_search_warnings_score_legend_and_list_status_all(self):
        class LowScoreClient(FakeServiceClient):
            async def query_knowledge(self, project_id, query, **kwargs):
                return {
                    "fused": [
                        {
                            "node_id": "ft-1",
                            "title": "一期存档挂号费",
                            "node_type": "Requirement",
                            "content": "旧版内容",
                            "score": 0.016,
                            "score_kind": "fulltext",
                            "rank_score": 0.016,
                            "rank_score_kind": "rrf",
                        }
                    ],
                    "degraded": False,
                    "candidates_total": 1,
                }

        tools, client, _ = _register(LowScoreClient())
        tokens = set_mcp_context(self._search_key(), "req-warn")
        try:
            result = await tools["search_knowledge"](
                query="挂号费", top_k=30, min_score=0.95, freshness="active"
            )
            assert result["top_k"] == 20
            assert result["freshness_filter"] == "active"
            assert "freshness" not in result
            assert "score" in result["score_legend"]
            assert "rank_score" in result["score_legend"]
            warnings = result.get("warnings") or []
            assert any("top_k_clamped" in str(w) for w in warnings)
            assert any("min_score_scope" in str(w) for w in warnings)

            listed = await tools["list_knowledge"](status="all", limit=999)
            assert client.calls[-1][2]["status"] == ""
            assert any("limit_clamped" in str(w) for w in listed.get("warnings") or [])
        finally:
            reset_mcp_context(tokens)

    async def test_get_knowledge_context_disambiguation_and_expand(self):
        class MultiFake(FakeServiceClient):
            async def query_knowledge(self, project_id, query, **kwargs):
                return {
                    "fused": [
                        {
                            "node_id": "n-1",
                            "title": "节点1",
                            "node_type": "Glossary",
                            "content": "a",
                        },
                        {
                            "node_id": "n-2",
                            "title": "节点2",
                            "node_type": "Glossary",
                            "content": "b",
                        },
                    ]
                }

        tools, client, _ = _register(MultiFake())
        tokens = set_mcp_context(self._search_key(), "req-ctx")
        try:
            ambiguous = await tools["get_knowledge_context"](query="术语")
            assert ambiguous["needs_disambiguation"] is True
            assert len(ambiguous["candidates"]) == 2
            assert ambiguous["items"] == []

            expanded = await tools["get_knowledge_context"](query="术语", seed_policy="top")
            assert expanded["node_id"] == "n-1"
            assert expanded["items"][0]["node_type"] == "Constraint"
            assert expanded["center"]["id"] == "n-1"

            ignored = await tools["get_knowledge_context"](node_id="n-1", query="术语", depth=9)
            assert any("query_ignored" in str(w) for w in ignored.get("warnings") or [])
            assert any("depth_clamped" in str(w) for w in ignored.get("warnings") or [])
        finally:
            reset_mcp_context(tokens)

    async def test_update_knowledge_version_check_and_submit(self):
        tools, client, audit = _register()
        tokens = set_mcp_context(self._search_key(), "req-update")
        try:
            conflict = await tools["update_knowledge"](
                node_id="n-1",
                operation_id="op-u1",
                expected_version=1,
                properties_patch={"definition": "新定义"},
            )
            assert conflict["error"]["code"] == "VERSION_CONFLICT"

            missing_version = await tools["update_knowledge"](
                node_id="n-1", operation_id="op-u2", content="新内容"
            )
            assert missing_version["error"]["code"] == "INVALID_ARGUMENTS"

            ok = await tools["update_knowledge"](
                node_id="n-1",
                operation_id="op-u3",
                expected_version=2,
                properties_patch={"definition": "新定义"},
                tags_add=["updated"],
            )
            assert ok["batch_id"] == "b-1"
            assert ok["base_version"] == 2
            call = client.calls[-1]
            assert call[0] == "submit"
            item = call[3][0]
            assert item["action"] == "update"
            assert item["entity_type"] == "Glossary"
            assert item["payload"]["node_id"] == "n-1"
            assert item["payload"]["base_version"] == 2
            assert item["payload"]["properties_patch"] == {"definition": "新定义"}
            assert call[5] == "update_node"
            assert audit.query(tool_name="update_knowledge")[-1]["detail"]["batch_id"] == "b-1"
        finally:
            reset_mcp_context(tokens)

    async def test_update_knowledge_replay_returns_existing_batch_before_version_check(self):
        class ReplayClient(FakeServiceClient):
            async def get_batch_by_operation(self, principal, project_id, operation_id):
                self.calls.append(("batch_op", project_id, operation_id, principal))
                return {
                    "batch_id": "b-old",
                    "project_id": project_id,
                    "submission_id": "sub-old",
                    "operation_id": operation_id,
                    "batch_type": "update_node",
                    "status": "approved",
                    "submitted_by": USER_A,
                    "reviewed_by": USER_A,
                    "review_comment": "auto_approved: no conflict detected",
                    "items": [
                        {
                            "item_type": "node",
                            "action": "update",
                            "payload": {"node_id": "n-1"},
                        }
                    ],
                    "conflict_hint": None,
                }

            async def get_knowledge_node(self, principal, node_id):
                raise AssertionError("幂等重放不应再读取节点或做版本校验")

        tools, client, _ = _register(ReplayClient())
        tokens = set_mcp_context(self._search_key(), "req-update-replay")
        try:
            replay = await tools["update_knowledge"](
                node_id="n-1",
                operation_id="op-replay",
                expected_version=1,
                content="新内容",
            )
            assert replay["batch_id"] == "b-old"
            assert replay["submission_id"] == "sub-old"
            assert replay["status"] == "approved"
            assert replay["decision"] == "auto_approved"
            assert all(call[0] != "submit" for call in client.calls)
        finally:
            reset_mcp_context(tokens)

    async def test_update_knowledge_replay_does_not_match_foreign_or_other_node_batch(self):
        def batch_for(submitted_by: str, node_id: str, batch_type: str = "update_node"):
            return {
                "batch_id": "b-other",
                "project_id": PROJECT_A,
                "submission_id": "sub-other",
                "operation_id": "op-shared",
                "batch_type": batch_type,
                "status": "approved",
                "submitted_by": submitted_by,
                "reviewed_by": submitted_by,
                "review_comment": "auto_approved: no conflict detected",
                "items": [
                    {
                        "item_type": "node",
                        "action": "update",
                        "payload": {"node_id": node_id},
                    }
                ],
            }

        class ForeignClient(FakeServiceClient):
            async def get_batch_by_operation(self, principal, project_id, operation_id):
                self.calls.append(("batch_op", project_id, operation_id, principal))
                return batch_for("another-user", "n-1")

        tools, client, _ = _register(ForeignClient())
        tokens = set_mcp_context(self._search_key(), "req-update-foreign")
        try:
            result = await tools["update_knowledge"](
                node_id="n-1",
                operation_id="op-shared",
                expected_version=2,
                content="新内容",
            )
            assert result["batch_id"] == "b-1"
            assert result["submission_id"] == "sub-1"
            assert any(call[0] == "submit" for call in client.calls)
        finally:
            reset_mcp_context(tokens)

        class ReusedClient(FakeServiceClient):
            async def get_batch_by_operation(self, principal, project_id, operation_id):
                self.calls.append(("batch_op", project_id, operation_id, principal))
                return batch_for(USER_A, "n-other")

        tools, client, _ = _register(ReusedClient())
        tokens = set_mcp_context(self._search_key(), "req-update-reused")
        try:
            result = await tools["update_knowledge"](
                node_id="n-1",
                operation_id="op-shared",
                expected_version=2,
                content="新内容",
            )
            assert result["error"]["code"] == "INVALID_ARGUMENTS"
            assert all(call[0] != "submit" for call in client.calls)
        finally:
            reset_mcp_context(tokens)

    async def test_update_knowledge_replay_does_not_call_human_approval_auto(self):
        class HumanReplayClient(FakeServiceClient):
            async def get_batch_by_operation(self, principal, project_id, operation_id):
                self.calls.append(("batch_op", project_id, operation_id, principal))
                return {
                    "batch_id": "b-human",
                    "project_id": project_id,
                    "submission_id": "sub-human",
                    "operation_id": operation_id,
                    "batch_type": "update_node",
                    "status": "approved",
                    "submitted_by": USER_A,
                    "reviewed_by": USER_A,
                    "review_comment": "人工复核通过",
                    "items": [
                        {
                            "item_type": "node",
                            "action": "update",
                            "payload": {"node_id": "n-1"},
                        }
                    ],
                }

        tools, _, _ = _register(HumanReplayClient())
        tokens = set_mcp_context(self._search_key(), "req-update-human")
        try:
            replay = await tools["update_knowledge"](
                node_id="n-1",
                operation_id="op-human",
                expected_version=1,
                content="新内容",
            )
            assert replay["batch_id"] == "b-human"
            assert replay["decision"] is None
        finally:
            reset_mcp_context(tokens)

    async def test_propose_knowledge_caps_and_dedupes_code_refs(self):
        tools, client, _ = _register()
        tokens = set_mcp_context(self._search_key(), "req-code-refs-cap")
        try:
            refs = [{"file_path": "src/dup.py"}] * 5 + [
                {"file_path": f"src/file_{index}.py"} for index in range(60)
            ]
            result = await tools["propose_knowledge"](
                operation_id="op-code-refs-cap",
                entity_type="CodeSnippet",
                title="代码引用上限",
                content="def run(): ...",
                properties={
                    "name": "run",
                    "type": "function",
                    "responsibility": "运行",
                    "file_path": "src/dup.py",
                },
                source={"code_refs": refs},
            )
            assert "error" not in result
            sent_refs = client.calls[-1][3][0]["payload"]["source"]["code_refs"]
            assert len(sent_refs) == 50
            assert sum(1 for ref in sent_refs if ref["file_path"] == "src/dup.py") == 1
        finally:
            reset_mcp_context(tokens)

    async def test_analyze_impact_scope_combines_sources(self, runtime_pg, seed_project):
        sync_factory = runtime_pg["sync_factory"]
        async_factory = runtime_pg["async_factory"]
        project_id = await seed_project(async_factory, name="impact")

        with sync_factory() as session:
            from reqradar.kernel.models import CodeDependency, CodeModule

            m1 = CodeModule(
                project_id=uuid.UUID(project_id),
                module_type="module",
                qualified_name="app.auth",
                short_name="auth",
                file_path="auth.py",
                line_start=1,
            )
            m2 = CodeModule(
                project_id=uuid.UUID(project_id),
                module_type="module",
                qualified_name="app.session",
                short_name="session",
                file_path="session.py",
                line_start=1,
            )
            session.add_all([m1, m2])
            session.flush()
            session.add(
                CodeDependency(
                    project_id=uuid.UUID(project_id),
                    source_module_id=m1.id,
                    target_module_id=m2.id,
                    dep_type="import",
                )
            )
            session.commit()

        class ImpactFake(FakeServiceClient):
            async def get_knowledge_node(self, principal, node_id):
                return {
                    "node_id": node_id,
                    "project_id": project_id,
                    "type": "Requirement",
                    "title": "登录",
                    "content": "需求正文",
                    "requirement_key": "REQ-1:v1",
                    "properties": {"external_id": "REQ-1", "module": "auth"},
                    "source": {"release_id": "1"},
                    "status": "approved",
                    "version": 1,
                }

            async def graph_traverse(self, principal, **kwargs):
                return {
                    "items": [
                        {
                            "node_id": "cs-1",
                            "project_id": project_id,
                            "type": "CodeSnippet",
                            "title": "auth 实现",
                            "content": "代码",
                            "properties": {"file_path": "auth.py"},
                            "edge_types": ["implements"],
                            "depth": 1,
                        },
                        {
                            "node_id": "pit-1",
                            "project_id": project_id,
                            "type": "Pitfall",
                            "title": "令牌过期踩坑",
                            "content": "坑",
                            "properties": {"symptom": "过期", "root_cause": "x", "solution": "y"},
                            "edge_types": ["described_by", "described_by"],
                            "depth": 1,
                        },
                        {
                            "node_id": "req-direct",
                            "project_id": project_id,
                            "type": "Requirement",
                            "title": "直接关联需求",
                            "content": "直接需求正文",
                            "properties": {"priority": "P1", "module": "auth"},
                            "edge_types": ["relates_to"],
                            "depth": 1,
                        },
                        {
                            "node_id": "req-indirect",
                            "project_id": project_id,
                            "type": "Requirement",
                            "title": "间接关联需求",
                            "content": "间接需求正文",
                            "properties": {"priority": "P2", "module": "auth"},
                            "edge_types": ["relates_to"],
                            "depth": 2,
                        },
                    ],
                    "truncated": False,
                }

            async def query_knowledge(self, project_id, query, **kwargs):
                return {
                    "fused": [{"node_id": "uncertain-1", "title": "候选", "node_type": "Glossary"}]
                }

        tools, _, _ = _register(ImpactFake(), db_factory=sync_factory)
        tokens = set_mcp_context(
            _key(scopes=["read", "write"], role="dev", project_id=project_id), "req-impact"
        )
        try:
            result = await tools["analyze_impact_scope"](requirement_id="n-req", depth=1)
            assert result["project_id"] == project_id
            assert result["summary"]["direct_code"] == 1
            assert result["summary"]["indirect_code"] == 1
            assert result["direct_code"][0]["file_path"] == "auth.py"
            assert result["direct_code"][0]["classification"] == "derived"
            assert result["direct_code"][0]["relation"] == "related_file_path_match"
            assert result["indirect_code"][0]["file_path"] == "session.py"
            assert result["indirect_code"][0]["classification"] == "derived"
            assert result["historical_issues"][0]["node_type"] == "Pitfall"
            assert result["historical_issues"][0]["edge_types"] == ["described_by"]
            assert result["direct_requirements"][0]["id"] == "req-direct"
            assert result["indirect_requirements"][0]["id"] == "req-indirect"
            assert result["summary"]["direct_requirements"] == 1
            assert result["summary"]["indirect_requirements"] == 1
            assert result["uncertain_candidates"][0]["classification"] == "potential"
            assert result["partial"] is False
        finally:
            reset_mcp_context(tokens)

    async def test_get_project_info_with_index_metadata(self, runtime_pg, seed_project):
        from sqlalchemy import update

        from reqradar.kernel.models import Project

        async_factory = runtime_pg["async_factory"]
        sync_factory = runtime_pg["sync_factory"]
        project_id = await seed_project(async_factory, name="profile-info")
        now = datetime.now(UTC)
        async with async_factory() as session:
            await session.execute(
                update(Project)
                .where(Project.id == uuid.UUID(project_id))
                .values(
                    description="测试项目",
                    status="ready",
                    indexed_at=now,
                    indexed_revision="abc123",
                    last_sync_at=now,
                    profile_data={
                        "schema_version": 2,
                        "scan_meta": {
                            "scanner": "repo_scan",
                            "scanned_at": "2026-12-23T08:00:00+00:00",
                        },
                        "description": "画像描述",
                        "tech_stack": {"backend": ["FastAPI"]},
                        "architecture_style": "分层架构",
                        "modules": [{"name": "auth", "description": "认证"}],
                        "health": {"score": 99},
                        "llm_analysis": "legacy",
                        "llm_status": "ok",
                    },
                    index_metadata={"status": "ready", "errors": [], "revision": "abc123"},
                )
            )
            await session.commit()

        class ReadyCognitionClient(FakeServiceClient):
            async def get_project_cognition(
                self, principal, project_id, *, level="summary", dimension=None
            ):
                data = await super().get_project_cognition(
                    principal, project_id, level=level, dimension=dimension
                )
                data = dict(data)
                data["index_status"] = "ready"
                data["profile_status"] = "present"
                data["dimensions_ready"] = 4
                data["attention_count"] = 1
                return data

        tools, client, _ = _register(ReadyCognitionClient(), db_factory=sync_factory)
        tokens = set_mcp_context(
            _key(scopes=["read", "write"], role="dev", project_id=project_id), "req-project"
        )
        try:
            result = await tools["get_project_info"]()
            assert result["project_id"] == project_id
            assert result["name"] == "profile-info"
            assert result["architecture"] == "分层架构"
            assert result["index_status"] == "ready"
            assert result["indexed_revision"] == "abc123"
            assert result["modules"][0]["name"] == "auth"
            assert result["profile_version"] == 2
            assert result["profile_updated_at"] == "2026-12-23T08:00:00+00:00"
            assert result["knowledge_summary"]["total"] == 2
            assert result.get("warnings", []) == []
            assert result["cognition"]["dimensions_ready"] == 4
            assert result["cognition"]["attention_count"] == 1
            assert result["cognition"]["index_status"] == result["index_status"]

            # 快照读取归一化剥离 legacy 派生键，不破坏旧字段
            from services.integration import mcp_project_data

            snapshot = mcp_project_data.read_project_snapshot(sync_factory, project_id)
            assert snapshot is not None
            assert snapshot["profile_data"]["schema_version"] == 2
            assert "health" not in snapshot["profile_data"]
            assert "llm_analysis" not in snapshot["profile_data"]
            assert "llm_status" not in snapshot["profile_data"]
        finally:
            reset_mcp_context(tokens)


class TestAuditAndMonitoring:
    def test_sanitize_arguments_summarizes_query_and_content(self):
        sanitized = sanitize_arguments(
            {
                "query": "x" * 200,
                "content": "y" * 500,
                "token": "secret-value",
                "nest": {"api_key": "abc", "items": list(range(30))},
            }
        )
        assert sanitized["query"]["length"] == 200
        assert sanitized["query"]["truncated"] is True
        assert sanitized["content"]["length"] == 500
        assert sanitized["token"] == "***REDACTED***"
        assert sanitized["nest"]["api_key"] == "***REDACTED***"
        assert sanitized["nest"]["items"][-1] == {"_omitted_count": 10}

    def test_audit_record_extended_fields_and_filters(self):
        audit = AuditLog()
        tokens = set_mcp_context(_key(), "req-a", "trace-a")
        try:
            audit.record(
                tool_name="search_knowledge",
                arguments={"query": "登录"},
                result_summary="ok",
                duration_ms=25,
                key_id="k-1",
                key_name="key-1",
                request_id="req-a",
                trace_id="trace-a",
                project_id=PROJECT_A,
                outcome="degraded",
                response_chars=123,
                returned_count=2,
                degraded_reason="rerank_unavailable",
                detail={"candidates_total": 5, "search_timing_ms": {"embed": 3.2}},
                success=True,
            )
            audit.record(
                tool_name="propose_knowledge",
                arguments={"operation_id": "op-1"},
                result_summary="error",
                duration_ms=5,
                key_id="k-1",
                request_id="req-b",
                success=False,
                outcome="error",
                error="boom",
                error_code="MCP_TOOL_ERROR",
            )
        finally:
            reset_mcp_context(tokens)
        degraded = audit.query(outcome="degraded")
        assert len(degraded) == 1
        entry = degraded[0]
        assert entry["trace_id"] == "trace-a"
        assert entry["project_id"] == PROJECT_A
        assert entry["response_chars"] == 123
        assert entry["returned_count"] == 2
        assert entry["degraded_reason"] == "rerank_unavailable"
        assert entry["detail"]["candidates_total"] == 5
        assert len(audit.query(q="boom")) == 1
        assert len(audit.query(request_id="req-a")) == 1
        assert audit.query_page(tool_name="search_knowledge")[1] == 1

    def test_prometheus_histogram_quantiles(self):
        text = """
# HELP reqradar_mcp_tool_duration_seconds test
reqradar_mcp_tool_duration_seconds_bucket{tool="search_knowledge",le="0.1"} 5
reqradar_mcp_tool_duration_seconds_bucket{tool="search_knowledge",le="0.5"} 10
reqradar_mcp_tool_duration_seconds_bucket{tool="search_knowledge",le="+Inf"} 10
reqradar_mcp_tool_duration_seconds_sum{tool="search_knowledge"} 2.0
reqradar_mcp_tool_duration_seconds_count{tool="search_knowledge"} 10
reqradar_mcp_tool_calls_total{tool="search_knowledge",status="success"} 8
reqradar_mcp_tool_calls_total{tool="search_knowledge",status="error"} 2
reqradar_mcp_tool_outcome_total{tool="search_knowledge",outcome="success"} 8
reqradar_mcp_tool_outcome_total{tool="search_knowledge",outcome="error"} 2
"""
        parsed = parse_prom_text(text)
        hists = [h for _, h in parsed.histograms["reqradar_mcp_tool_duration_seconds"]]
        merged = merge_histograms(hists)
        assert histogram_quantile(merged, 0.5) is not None
        quantiles = quantiles_ms(hists)
        assert quantiles["count"] == 10
        assert quantiles["p50"] is not None
        assert parsed.counters["reqradar_mcp_tool_calls_total"][0][1] == 8

    def test_trace_overview_and_search_performance(self, runtime_pg):
        sync_factory = runtime_pg["sync_factory"]
        now = datetime.now(UTC)
        with sync_factory() as session:
            key = MCPAccessKey(
                key_id="k-stat",
                key_prefix="rr_mcp_x",
                key_hash="h",
                name="stats-key",
                scopes=["read"],
                is_active=True,
                role="dev",
                project_id=None,
            )
            session.add(key)
            session.flush()
            for idx in range(3):
                session.add(
                    MCPToolCall(
                        access_key_id=key.id,
                        tool_name="search_knowledge",
                        request_id=f"req-{idx}",
                        trace_id=f"trace-{idx}",
                        arguments_json={},
                        result_summary="ok",
                        outcome="degraded" if idx == 2 else "success",
                        duration_ms=100 + idx * 50,
                        response_chars=500,
                        returned_count=2,
                        degraded_reason="rerank_fallback" if idx == 2 else None,
                        detail={
                            "search_timing_ms": {"hybrid_total": 80.0 + idx, "embed": 20.0},
                            "candidates_total": 5,
                            "returned": 2,
                        },
                        success=True,
                        created_at=now - timedelta(minutes=5 - idx),
                    )
                )
            session.add(
                MCPToolCall(
                    tool_name="propose_knowledge",
                    request_id="req-old",
                    outcome="error",
                    duration_ms=10,
                    success=False,
                    error_code="BOOM",
                    error_message="failed",
                    project_id=None,
                    detail={},
                    created_at=now - timedelta(hours=2),
                )
            )
            session.commit()

        sampler = MetricsSampler()
        overview = build_overview(sync_factory, sampler, "1h")
        assert overview["current"]["total"] == 3
        assert overview["current"]["degraded"] == 1
        assert overview["current"]["error"] == 0
        assert overview["by_tool"][0]["tool_name"] == "search_knowledge"
        assert overview["by_tool"][0]["p95_ms"] is not None

        perf = build_search_performance(sync_factory, "1h", slow_limit=2)
        assert perf["current"]["overall"]["total"] == 3
        assert perf["current"]["phases"]["hybrid_total"]["sample_count"] == 3
        assert perf["current"]["phases"]["embed"]["p50_ms"] == 20.0
        assert len(perf["slow_calls"]) == 2
        assert perf["slow_calls"][0]["duration_ms"] == 200
        assert perf["slow_calls"][0]["degraded_reason"] == "rerank_fallback"
        assert perf["slow_calls"][0]["search_timing_ms"]["embed"] == 20.0

        usage = build_key_usage(sync_factory)
        assert usage["k-stat"]["call_count"] == 3
        assert usage["k-stat"]["degraded_count"] == 1
        assert usage["k-stat"]["last_call_at"] is not None

    def test_metrics_sampler_series_from_snapshots(self, monkeypatch):
        sampler = MetricsSampler(interval_seconds=60)
        snapshots = [
            {
                "timestamp": "2026-12-23T00:00:00+00:00",
                "gateway": {
                    "tool_calls": {
                        "total": 10,
                        "by_tool": {"search_knowledge": 10},
                        "by_outcome": {"success": 9, "degraded": 1, "error": 0},
                    },
                    "tool_duration_ms": {"overall": {"p50": 10, "p95": 20, "p99": 30}},
                },
                "knowledge": {},
                "embedding": {},
                "degraded_services": [],
            },
            {
                "timestamp": "2026-12-23T00:01:00+00:00",
                "gateway": {
                    "tool_calls": {
                        "total": 16,
                        "by_tool": {"search_knowledge": 16},
                        "by_outcome": {"success": 15, "degraded": 1, "error": 0},
                    },
                    "tool_duration_ms": {"overall": {"p50": 12, "p95": 22, "p99": 32}},
                },
                "knowledge": {},
                "embedding": {},
                "degraded_services": [],
            },
        ]
        calls = iter(snapshots)

        async def fake_collect():
            return next(calls)

        monkeypatch.setattr(
            "services.integration.mcp_monitor.collect_metrics_snapshot", fake_collect
        )
        asyncio.run(sampler.sample_once())
        asyncio.run(sampler.sample_once())
        series = sampler.series("1h")
        assert len(series) == 2
        assert series[0]["calls"] == 0
        assert series[1]["calls"] == 6
        assert series[1]["success"] == 6
        assert series[1]["p95_ms"] == 22


class TestKeyRotation:
    def test_rotate_key_keeps_permissions_and_revokes_old(self, runtime_pg):
        km = KeyManager()
        km.set_session_factory(runtime_pg["sync_factory"])
        raw, old = km.generate_key(
            "dev-key",
            ["read", "write"],
            user_id=USER_A,
            project_id=PROJECT_A,
            role="dev",
        )
        rotated = km.rotate_key(old.key_id)
        assert rotated is not None
        new_raw, new = rotated
        assert new_raw != raw
        assert new.key_id != old.key_id
        assert new.role == "dev"
        assert new.scopes == ["read", "write"]
        assert new.project_id == PROJECT_A
        assert km.verify_key(raw) is None
        assert km.verify_key(new_raw) is not None

    def test_raw_key_contains_key_id_and_cross_worker_revocation(self, runtime_pg):
        km1 = KeyManager()
        km2 = KeyManager()
        km1.set_session_factory(runtime_pg["sync_factory"])
        km2.set_session_factory(runtime_pg["sync_factory"])
        raw, ak = km1.generate_key(
            "shared-key",
            ["read"],
            user_id=USER_A,
            project_id=PROJECT_A,
            role="dev",
        )
        assert raw.removeprefix("rr_mcp_").split("_", 1)[0] == ak.key_id
        assert km2.verify_key(raw) is not None
        assert km2.revoke_key(ak.key_id) is True
        assert km1.verify_key(raw) is None


def test_compact_batch_uses_reported_item_count():
    out = compact_batch({'batch_id': 'b', 'items': None, 'item_count': 3}, 'summary')
    assert out['item_count'] == 3
    assert 'items' not in out


def test_compact_batch_marks_omitted_items_without_item_list():
    out = compact_batch({'batch_id': 'b', 'items': None, 'item_count': 3}, 'standard')
    assert out['item_count'] == 3
    assert out['items'] == []
    assert out['items_omitted'] is True
    assert out['truncated'] is True
    assert out['omitted_count'] == 3

