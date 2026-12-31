"""MCP 身份闭环单测：Key 绑定/scope/项目归属/Principal/限流/工具审计。"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from services.integration.mcp_audit import AuditLog
from services.integration.mcp_identity import (
    AuthFailureLimiter,
    MCPIdentityError,
    TokenBucketLimiter,
    build_principal_for_key,
    get_current_access_key,
    require_tool_access,
    reset_mcp_context,
    resolve_project_id,
    set_mcp_context,
    tool_allowed_for_key,
)
from services.integration.mcp_keys import AccessKey, KeyManager, normalize_mcp_role

PROJECT_A = str(uuid.uuid4())
PROJECT_B = str(uuid.uuid4())
USER_A = str(uuid.uuid4())


def _key(**kw) -> AccessKey:
    data = {
        "key_id": "k-1",
        "name": "key-1",
        "key_hash": "h",
        "scopes": ["read"],
        "user_id": USER_A,
        "project_id": PROJECT_A,
        "role": "pm",
    }
    data.update(kw)
    return AccessKey(**data)


class TestKeyBinding:
    def test_generate_key_binds_identity(self):
        km = KeyManager()
        raw, ak = km.generate_key(
            "ci",
            ["read", "write"],
            user_id=USER_A,
            project_id=PROJECT_A,
            role="pm",
        )
        assert raw.startswith("rr_mcp_")
        assert ak.user_id == USER_A
        assert ak.project_id == PROJECT_A
        assert ak.role == "pm"
        verified = km.verify_key(raw)
        assert verified is not None
        assert verified.project_id == PROJECT_A
        listed = km.list_keys()[0]
        assert listed["project_id"] == PROJECT_A
        assert listed["user_id"] == USER_A
        assert listed["role"] == "pm"

    def test_role_normalization(self):
        assert normalize_mcp_role("admin") == "admin"
        assert normalize_mcp_role("user") == "pm"
        assert normalize_mcp_role("") == "dev"


class TestToolAccess:
    def test_no_context_denied(self):
        with pytest.raises(MCPIdentityError) as exc:
            require_tool_access("search_knowledge")
        assert exc.value.code == "MCP_UNAUTHENTICATED"

    def test_unbound_key_denied(self):
        key = _key(project_id=None)
        tokens = set_mcp_context(key, "req-1")
        try:
            with pytest.raises(MCPIdentityError) as exc:
                require_tool_access("search_knowledge")
            assert exc.value.code == "MCP_KEY_UNBOUND"
        finally:
            reset_mcp_context(tokens)

    def test_scope_and_role_checks(self):
        read_key = _key(scopes=["read"], role="dev")
        write_key = _key(scopes=["read", "write"], role="dev")
        assert tool_allowed_for_key(read_key, "search_knowledge") is True
        assert tool_allowed_for_key(read_key, "propose_knowledge") is False
        assert tool_allowed_for_key(write_key, "propose_knowledge") is True
        assert tool_allowed_for_key(write_key, "review_knowledge_batch") is False
        admin_key = _key(scopes=["read", "write", "admin"], role="admin")
        assert tool_allowed_for_key(admin_key, "review_knowledge_batch") is True
        # 治理验证工具仅允许 pm/admin，dev 即使有 write scope 也拒绝
        assert tool_allowed_for_key(write_key, "verify_knowledge_node") is False
        pm_write_key = _key(scopes=["read", "write"], role="pm")
        assert tool_allowed_for_key(pm_write_key, "verify_knowledge_node") is True

        tokens = set_mcp_context(read_key, "req-2")
        try:
            with pytest.raises(MCPIdentityError) as exc:
                require_tool_access("propose_knowledge")
            assert exc.value.code == "MCP_SCOPE_FORBIDDEN"
        finally:
            reset_mcp_context(tokens)

    def test_cross_project_denied_and_resolve(self):
        key = _key()
        tokens = set_mcp_context(key, "req-3")
        try:
            with pytest.raises(MCPIdentityError) as exc:
                require_tool_access("search_knowledge", project_id=PROJECT_B)
            assert exc.value.code == "MCP_PROJECT_FORBIDDEN"
            assert resolve_project_id(key, None) == PROJECT_A
            assert resolve_project_id(key, PROJECT_A) == PROJECT_A
            with pytest.raises(MCPIdentityError):
                resolve_project_id(key, PROJECT_B)
            assert require_tool_access("search_knowledge").key_id == "k-1"
        finally:
            reset_mcp_context(tokens)

    def test_build_principal_uses_key_identity(self):
        key = _key(role="admin", scopes=["read", "write", "admin"])
        principal = build_principal_for_key(key, project_id=PROJECT_A, request_id="req-x")
        assert principal.actor_id == USER_A
        assert principal.role == "admin"
        assert principal.key_id == "k-1"
        assert principal.request_id == "req-x"
        assert str(next(iter(principal.project_scope))) == PROJECT_A
        assert principal.caller_service == ""


class TestLimiters:
    def test_token_bucket(self):
        limiter = TokenBucketLimiter(capacity=2, refill_per_second=1.0)
        assert limiter.allow("k1", now=0.0)[0] is True
        assert limiter.allow("k1", now=0.0)[0] is True
        allowed, retry = limiter.allow("k1", now=0.0)
        assert allowed is False
        assert retry > 0
        # 1 秒后补充 1 个令牌
        assert limiter.allow("k1", now=1.0)[0] is True
        # 不同 key 独立桶
        assert limiter.allow("k2", now=1.0)[0] is True

    def test_auth_failure_limiter(self):
        limiter = AuthFailureLimiter(max_failures=2, window_seconds=60)
        assert limiter.is_blocked("1.2.3.4", now=0.0) is False
        limiter.record_failure("1.2.3.4", now=0.0)
        limiter.record_failure("1.2.3.4", now=1.0)
        assert limiter.is_blocked("1.2.3.4", now=2.0) is True
        assert limiter.is_blocked("5.6.7.8", now=2.0) is False
        # 窗口过期后恢复
        assert limiter.is_blocked("1.2.3.4", now=70.0) is False


class TestAuthMiddleware:
    def test_middleware_sets_context_and_request_id(self):
        from services.integration.mcp_keys import KeyManager
        from services.integration.mcp_server import MCPAuthMiddleware

        km = KeyManager()
        raw, ak = km.generate_key("mw", ["read"], user_id=USER_A, project_id=PROJECT_A, role="pm")
        seen: dict = {}

        async def inner_app(scope, receive, send):
            key = get_current_access_key()
            seen["key_id"] = key.key_id if key else None
            seen["request_id"] = scope["state"]["request_id"]

        middleware = MCPAuthMiddleware(inner_app, km)
        messages: list[dict] = []

        async def send(message):
            messages.append(message)

        async def receive():
            return {"type": "http.request"}

        scope = {
            "type": "http",
            "path": "/mcp",
            "headers": [
                (b"authorization", f"Bearer {raw}".encode()),
                (b"x-request-id", b"req-123"),
            ],
            "client": ("127.0.0.1", 1234),
            "state": {},
        }
        asyncio.run(middleware(scope, receive, send))
        assert seen == {"key_id": ak.key_id, "request_id": "req-123"}
        assert get_current_access_key() is None

    def test_middleware_rate_limit_and_auth_fail_limit(self):
        from services.integration.mcp_keys import KeyManager
        from services.integration.mcp_server import MCPAuthMiddleware

        km = KeyManager()
        raw, _ = km.generate_key("mw2", ["read"], project_id=PROJECT_A)

        async def inner_app(scope, receive, send):
            return None

        limiter = TokenBucketLimiter(capacity=1, refill_per_second=0.01)
        fail_limiter = AuthFailureLimiter(max_failures=2, window_seconds=60)
        middleware = MCPAuthMiddleware(
            inner_app,
            km,
            rate_limiter=limiter,
            auth_failure_limiter=fail_limiter,
        )

        async def call(headers):
            messages: list[dict] = []

            async def send(message):
                messages.append(message)

            async def receive():
                return {"type": "http.request"}

            scope = {
                "type": "http",
                "path": "/mcp",
                "headers": headers,
                "client": ("127.0.0.1", 1234),
                "state": {},
            }
            await middleware(scope, receive, send)
            return messages[0]["status"] if messages else 200

        good_headers = [(b"authorization", f"Bearer {raw}".encode())]
        assert asyncio.run(call(good_headers)) == 200
        assert asyncio.run(call(good_headers)) == 429
        bad_headers = [(b"authorization", b"Bearer wrong")]
        assert asyncio.run(call(bad_headers)) == 401
        assert asyncio.run(call(bad_headers)) == 401
        # 认证失败超过阈值后直接 429（即使带正确 key）
        assert asyncio.run(call(good_headers)) == 429


class TestToolPolicyMiddleware:
    def test_list_tools_filtered_by_scope(self):
        from services.integration.mcp_policy import MCPToolPolicyMiddleware

        tools = [
            SimpleNamespace(name="search_knowledge"),
            SimpleNamespace(name="propose_knowledge"),
            SimpleNamespace(name="review_knowledge_batch"),
        ]

        async def call_next(context):
            return tools

        middleware = MCPToolPolicyMiddleware()
        key = _key(scopes=["read"])
        tokens = set_mcp_context(key, "req")
        try:
            listed = asyncio.run(middleware.on_list_tools(None, call_next))
        finally:
            reset_mcp_context(tokens)
        assert [t.name for t in listed] == ["search_knowledge"]

        write_key = _key(scopes=["read", "write"])
        tokens = set_mcp_context(write_key, "req")
        try:
            listed = asyncio.run(middleware.on_list_tools(None, call_next))
        finally:
            reset_mcp_context(tokens)
        assert [t.name for t in listed] == ["search_knowledge", "propose_knowledge"]


class FakeServiceClient:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def query_knowledge(
        self,
        project_id,
        query,
        knowledge_types=None,
        top_k=10,
        *,
        principal=None,
        tags=None,
        freshness=None,
        confidence_min=None,
        min_score=None,
        match_mode="all",
        fields=None,
        include_full_content=False,
        skip_rerank=False,
    ):
        self.calls.append(
            (
                "query",
                project_id,
                query,
                principal,
                {
                    "knowledge_types": knowledge_types,
                    "tags": tags,
                    "freshness": freshness,
                    "min_score": min_score,
                },
            )
        )
        return {
            "fused": [
                {
                    "node_id": "n-1",
                    "title": "术语",
                    "content": "内容",
                    "node_type": "Glossary",
                    "score": 0.9,
                    "rank_score": 0.03,
                    "rank_score_kind": "rrf",
                    "score_kind": "vector",
                    "vector_ready": True,
                    "confidence_score": 0.8,
                    "freshness": "active",
                    "status": "approved",
                    "properties": {"term": "术语", "definition": "内容"},
                    "source": {"origin": "import"},
                    "tags": ["domain"],
                }
            ],
            "degraded": False,
            "degraded_reason": None,
            "rerank_status": "executed",
            "query_terms": ["术语"],
            "candidates_total": 1,
            "timing_ms": {"hybrid_total": 12.5, "embed": 4.0, "fuse": 1.0, "rerank": 2.0},
        }

    async def get_knowledge_stats(self, principal, project_id):
        self.calls.append(("stats", project_id, principal))
        return {
            "project_id": project_id,
            "total": 2,
            "approved": 2,
            "archived": 0,
            "by_type": {"Glossary": 1, "Requirement": 1},
            "by_freshness": {"active": 2},
        }

    async def get_project_cognition(
        self, principal, project_id, *, level="summary", dimension=None
    ):
        self.calls.append(("cognition", project_id, principal, level, dimension))
        dimensions = [
            {
                "key": "identity",
                "label": "Identity & Business Context",
                "status": "ready",
                "item_count": 2,
                "stale_count": 0,
                "pending_count": 0,
                "signals": ["glossary", "requirement"],
            },
            {
                "key": "governance",
                "label": "Engineering Governance",
                "status": "ready",
                "item_count": 1,
                "stale_count": 0,
                "pending_count": 0,
                "signals": ["constraint"],
            },
            {
                "key": "technology",
                "label": "Technology & Code",
                "status": "empty",
                "item_count": 0,
                "stale_count": 0,
                "pending_count": 0,
                "signals": [],
            },
        ]
        return {
            "project_id": project_id,
            "profile_status": "present",
            "index_status": "unknown",
            "source_revisions": {},
            "knowledge_total": 2,
            "pending_reviews": 0,
            "by_type": {"Glossary": 1, "Requirement": 1, "Constraint": 1},
            "by_freshness": {"active": 3},
            "dimensions": dimensions,
            "dimensions_ready": 2,
            "attention": [],
            "attention_count": 0,
            "key_items": [
                {
                    "node_id": "n-1",
                    "node_type": "Glossary",
                    "title": "术语",
                    "freshness": "active",
                }
            ],
        }

    async def get_knowledge_node(self, principal, node_id):
        self.calls.append(("node", node_id, principal))
        if node_id == "missing":
            return {}
        if node_id == "n-other":
            return {
                "node_id": "n-other",
                "project_id": PROJECT_B,
                "type": "Glossary",
                "title": "其他项目",
                "content": "内容",
                "properties": {},
                "status": "approved",
                "version": 1,
            }
        return {
            "node_id": node_id,
            "project_id": PROJECT_A,
            "type": "Glossary",
            "title": "术语",
            "content": "内容",
            "properties": {"term": "术语", "definition": "内容"},
            "source": {"origin": "import"},
            "status": "approved",
            "freshness": "active",
            "version": 2,
            "confidence_score": 0.8,
        }

    async def graph_traverse(
        self,
        principal,
        *,
        project_id,
        node_id,
        depth=1,
        limit=100,
        edge_types=None,
        node_types=None,
        barrier_node_types=None,
    ):
        self.calls.append(("traverse", project_id, node_id, depth, edge_types, node_types))
        return {
            "project_id": project_id,
            "node_id": node_id,
            "items": [
                {
                    "node_id": "n-2",
                    "project_id": project_id,
                    "type": "Constraint",
                    "title": "关联节点",
                    "content": "约束内容",
                    "properties": {"constraint_type": "arch", "description": "约束"},
                    "status": "approved",
                    "freshness": "active",
                    "edge_types": ["relates_to"],
                    "depth": 1,
                }
            ],
            "total": 1,
            "truncated": False,
        }

    async def list_knowledge(self, principal, project_id, *, params=None):
        self.calls.append(("list", project_id, params, principal))
        return {
            "items": [
                {
                    "node_id": "n-1",
                    "project_id": project_id,
                    "title": "术语",
                    "content": "内容",
                    "type": "Glossary",
                    "status": "approved",
                    "freshness": "active",
                    "confidence_score": 0.8,
                    "properties": {"term": "术语", "definition": "内容"},
                    "source": {"origin": "import"},
                }
            ],
            "total": 1,
            "limit": 20,
            "offset": 0,
            "has_more": False,
        }

    async def submit_knowledge(
        self, principal, *, project_id, operation_id, items, batch_type="submit_knowledge"
    ):
        self.calls.append(("submit", project_id, operation_id, items, principal, batch_type))
        return {
            "submission_id": "sub-1",
            "batch_id": "b-1",
            "status": "pending_review",
            "decision": None,
            "conflict_hint": None,
            "created": [],
            "items": items,
        }

    async def get_knowledge_batch(self, principal, batch_id):
        self.calls.append(("batch", batch_id, principal))
        return {
            "batch_id": batch_id,
            "project_id": PROJECT_A,
            "submission_id": "sub-1",
            "operation_id": "op-1",
            "status": "pending_review",
        }

    async def get_batch_by_operation(self, principal, project_id, operation_id):
        from services.integration.client import ServiceClientError

        self.calls.append(("batch_op", project_id, operation_id, principal))
        if operation_id == "missing-op" or operation_id.startswith("op-u"):
            raise ServiceClientError("BATCH_NOT_FOUND", "not found", status_code=404)
        return {
            "batch_id": "b-op",
            "project_id": project_id,
            "submission_id": "sub-op",
            "operation_id": operation_id,
            "status": "pending_review",
        }

    async def list_submission_batches(self, principal, submission_id):
        self.calls.append(("submission", submission_id, principal))
        return {
            "submission_id": submission_id,
            "batches": [
                {"batch_id": "b-1", "project_id": PROJECT_A},
                {"batch_id": "b-2", "project_id": PROJECT_B},
            ],
        }

    async def get_session_detail(self, session_id, project_id=None, *, principal=None):
        self.calls.append(("session", session_id, principal))
        if session_id == "s-own":
            return {
                "session_id": "s-own",
                "project_id": PROJECT_A,
                "status": "ACTIVE",
                "title": "v1.3 会话",
                "input_snapshot": {"requirement_text": "需求正文"},
                "artifacts": [
                    {
                        "id": "a-1",
                        "artifact_type": "REPORT",
                        "current_revision_id": "r-1",
                    }
                ],
                "runs": [{"id": "run-1", "status": "SUCCESS"}],
                "finalization": {"status": "NONE"},
            }
        return {"session_id": session_id, "project_id": PROJECT_B, "artifacts": [], "runs": []}

    async def list_session_artifacts(self, session_id, project_id=None, *, principal=None):
        self.calls.append(("artifacts", session_id, principal))
        return {
            "artifacts": [
                {
                    "id": "a-1",
                    "artifact_type": "REPORT",
                    "status": "ACTIVE",
                    "current_revision_id": "r-1",
                }
            ]
        }

    async def get_artifact_revision(self, revision_id, project_id=None, *, principal=None):
        self.calls.append(("revision", revision_id, principal))
        return {
            "id": revision_id,
            "revision_no": 2,
            "content": "---\ntemplate_key: REQUIREMENT_ANALYSIS\n---\n\n# 报告正文",
            "template_key": "REQUIREMENT_ANALYSIS",
            "template_version": "v1",
            "quality_status": "PASS",
            "validation_status": "VALID",
        }

    async def get_evidence(self, session_id, evidence_type=None, limit=50, offset=0, *, project_id=None, principal=None):
        self.calls.append(("evidence", session_id, offset, principal))
        return {"items": [{"evidence_id": "ev-1", "content": "证据", "evidence_type": "code_evidence"}]}

    async def get_sessions(self, project_id, status=None, limit=20, *, principal=None):
        self.calls.append(("sessions", project_id, principal))
        return {
            "sessions": [
                {
                    "session_id": "s-own",
                    "project_id": project_id,
                    "status": "ACTIVE",
                    "title": "v1.3 会话",
                    "input_snapshot": {"requirement_text": "需求正文"},
                }
            ]
        }

    async def verify_knowledge_node(self, principal, node_id, *, note=None):
        self.calls.append(("verify", node_id, note, principal))
        return {
            "node_id": node_id,
            "project_id": PROJECT_A,
            "freshness": "active",
            "confidence_score": 0.9,
            "version": 2,
            "quality": {"verification_count": 1},
        }

    async def review_knowledge_batch(self, principal, batch_id, *, action, review_comment=None):
        self.calls.append(("review", batch_id, action, review_comment, principal))
        return {
            "batch_id": batch_id,
            "project_id": PROJECT_A,
            "status": "approved" if action == "approve" else "rejected",
            "decision": None,
            "created": [],
            "conflict_hint": None,
        }


def _register_fake_tools():
    from services.integration.mcp_tools import register_tools

    tools: dict[str, object] = {}

    class FakeMCP:
        def tool(self):
            def decorator(fn):
                tools[fn.__name__] = fn
                return fn

            return decorator

    audit = AuditLog()
    client = FakeServiceClient()
    register_tools(FakeMCP(), client, audit, KeyManager())
    return tools, client, audit


class TestMcpToolsIdentity:
    def test_search_enforces_project_and_records_audit(self):
        tools, client, audit = _register_fake_tools()
        key = _key(scopes=["read"], role="pm")
        tokens = set_mcp_context(key, "req-tool-1")
        try:
            denied = asyncio.run(tools["search_knowledge"](project_id=PROJECT_B, query="术语"))
            assert denied["error"]["code"] == "MCP_PROJECT_FORBIDDEN"
            assert client.calls == []

            ok = asyncio.run(tools["search_knowledge"](query="术语"))
            assert ok["items"][0]["node_type"] == "Glossary"
            assert ok["items"][0]["summary"] == "内容"
            assert "properties" not in ok["items"][0]
            call = client.calls[-1]
            assert call[0] == "query"
            assert call[1] == PROJECT_A
            principal = call[3]
            assert principal.actor_id == USER_A
            assert principal.key_id == "k-1"
            assert principal.request_id == "req-tool-1"
            entries = audit.query(tool_name="search_knowledge")
            assert entries[-1]["key_id"] == "k-1"
            assert entries[-1]["request_id"] == "req-tool-1"
            assert entries[-1]["success"] is True
            assert entries[-1]["outcome"] == "success"
            assert entries[-1]["detail"]["search_timing_ms"]["hybrid_total"] == 12.5
            assert entries[-1]["response_chars"] > 0
            # 拒绝调用也写审计
            denied_entries = [
                e for e in audit.query(tool_name="search_knowledge") if not e["success"]
            ]
            assert denied_entries
        finally:
            reset_mcp_context(tokens)

    def test_propose_requires_write_scope_and_passes_source(self):
        tools, client, audit = _register_fake_tools()
        read_key = _key(scopes=["read"])
        tokens = set_mcp_context(read_key, "req-2")
        try:
            denied = asyncio.run(
                tools["propose_knowledge"](
                    operation_id="op-1",
                    entity_type="Glossary",
                    title="术语",
                    content="定义",
                    properties={"term": "术语", "definition": "定义"},
                )
            )
            assert denied["error"]["code"] == "MCP_SCOPE_FORBIDDEN"
            assert client.calls == []
        finally:
            reset_mcp_context(tokens)

        write_key = _key(scopes=["read", "write"], role="dev")
        tokens = set_mcp_context(write_key, "req-3")
        try:
            result = asyncio.run(
                tools["propose_knowledge"](
                    operation_id="op-1",
                    entity_type="Glossary",
                    title="术语",
                    content="定义",
                    properties={"term": "术语", "definition": "定义"},
                    file_path="glossary.md",
                )
            )
            assert result["status"] == "pending_review"
            call = client.calls[-1]
            assert call[0] == "submit"
            items = call[3]
            assert items[0]["payload"]["source"]["origin"] == "mcp"
            assert items[0]["payload"]["source"]["agent_key_id"] == "k-1"
            assert items[0]["payload"]["source"]["file_path"] == "glossary.md"
            assert call[4].role == "dev"
            assert call[5] == "submit_dev_artifacts"
            assert audit.query(tool_name="propose_knowledge")[-1]["key_id"] == "k-1"
        finally:
            reset_mcp_context(tokens)

    def test_session_tools_enforce_project_ownership(self):
        tools, client, audit = _register_fake_tools()
        key = _key(scopes=["read"])
        tokens = set_mcp_context(key, "req-4")
        try:
            denied = asyncio.run(tools["get_session_detail"](session_id="s-other"))
            assert denied["error"]["code"] == "MCP_PROJECT_FORBIDDEN"

            denied_evidence = asyncio.run(tools["get_evidence"](session_id="s-other"))
            assert denied_evidence["error"]["code"] == "MCP_PROJECT_FORBIDDEN"

            own = asyncio.run(tools["get_session_detail"](session_id="s-own"))
            assert own["session_id"] == "s-own"
            assert "config" not in own
            evidence = asyncio.run(tools["get_evidence"](session_id="s-own"))
            assert evidence["items"][0]["id"] == "ev-1"

            sessions = asyncio.run(tools["list_sessions"](project_id=PROJECT_B))
            assert sessions["error"]["code"] == "MCP_PROJECT_FORBIDDEN"
            own_sessions = asyncio.run(tools["list_sessions"]())
            assert own_sessions["items"][0]["session_id"] == "s-own"
        finally:
            reset_mcp_context(tokens)

    def test_list_knowledge_context_batch_submission_tools(self):
        tools, client, audit = _register_fake_tools()
        key = _key(scopes=["read", "write"])
        tokens = set_mcp_context(key, "req-5")
        try:
            listed = asyncio.run(tools["list_knowledge"](node_type="Glossary"))
            assert listed["items"][0]["id"] == "n-1"
            assert listed["total"] == 1

            context = asyncio.run(tools["get_knowledge_context"](node_id="n-1"))
            assert context["items"][0]["node_type"] == "Constraint"
            assert context["center"]["id"] == "n-1"
            assert context["groups"] == {"Constraint": 1}

            batch = asyncio.run(tools["get_knowledge_batch"](batch_id="b-1"))
            assert batch["status"] == "pending_review"

            submission = asyncio.run(tools["get_submission"](submission_id="sub-1"))
            assert submission["total"] == 1
            assert submission["batches"][0]["batch_id"] == "b-1"

            verified = asyncio.run(tools["verify_knowledge_node"](node_id="n-1", note="复核"))
            assert verified["confidence_score"] == 0.9
        finally:
            reset_mcp_context(tokens)

    def test_admin_review_tool_requires_admin_role_and_scope(self):
        tools, client, audit = _register_fake_tools()
        pm_key = _key(scopes=["read", "write"], role="pm")
        tokens = set_mcp_context(pm_key, "req-6")
        try:
            denied = asyncio.run(tools["review_knowledge_batch"](batch_id="b-1", action="approve"))
            assert denied["error"]["code"] == "MCP_SCOPE_FORBIDDEN"
            assert client.calls == []
        finally:
            reset_mcp_context(tokens)

        admin_key = _key(scopes=["read", "write", "admin"], role="admin")
        tokens = set_mcp_context(admin_key, "req-7")
        try:
            approved = asyncio.run(
                tools["review_knowledge_batch"](
                    batch_id="b-1", action="approve", review_comment="ok"
                )
            )
            assert approved["status"] == "approved"
            no_reason = asyncio.run(
                tools["review_knowledge_batch"](batch_id="b-1", action="reject")
            )
            assert no_reason["error"]["code"] == "INVALID_ARGUMENTS"
            assert audit.query(tool_name="review_knowledge_batch")[-1]["key_id"] == "k-1"
        finally:
            reset_mcp_context(tokens)
