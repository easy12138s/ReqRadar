"""API Service BFF 综合测试 — 30+ 测试覆盖全部路由与认证依赖。"""

from __future__ import annotations

import ast
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

VALID_TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.test"
_TEST_PROJECT_IDS = [
    "p-001",
    "11111111-1111-1111-1111-111111111111",
    "22222222-2222-2222-2222-222222222222",
]
VALID_USER = {
    "user_id": "u-001",
    "username": "tester",
    "email": "tester@example.com",
    "role": "user",
    "is_active": True,
    "project_scope": list(_TEST_PROJECT_IDS),
    "project_roles": {pid: "pm" for pid in _TEST_PROJECT_IDS},
}
ADMIN_USER = {
    **VALID_USER,
    "role": "admin",
    "is_superuser": True,
    "project_scope": None,
    "project_roles": None,
}
AUTH_HEADER = {"Authorization": f"Bearer {VALID_TOKEN}"}


@pytest.fixture()
def mock_client():
    """构造一个全部方法都 stub 化的 AsyncMock ServiceClient。"""
    client = AsyncMock()

    client.verify_token.return_value = {"valid": True, "user": VALID_USER}

    client.create_session.return_value = {
        "session_id": "s-001",
        "project_id": "p-001",
        "status": "READY",
        "created_at": "2026-06-01T10:00:00Z",
        "config": {},
        "state": {"context_usage": 0, "current_step": 0, "current_phase": "INIT"},
    }

    client.get_session.return_value = {
        "session_id": "s-001",
        "project_id": "p-001",
        "status": "RUNNING",
        "created_at": "2026-06-01T10:00:00Z",
        "started_at": "2026-06-01T10:00:05Z",
        "finished_at": None,
        "config": {},
        "state": {"context_usage": 45000, "current_step": 12, "current_phase": "ANALYSIS"},
    }

    client.start_session.return_value = {
        "session_id": "s-001",
        "status": "RUNNING",
        "started_at": "2026-06-01T10:00:05Z",
        "resumed_from_version": None,
        "state": {"context_usage": 0, "current_step": 0, "current_phase": "INIT"},
    }

    client.cancel_session.return_value = {
        "session_id": "s-001",
        "status": "CANCELLING",
        "message": "Cancellation requested",
    }

    client.create_checkpoint.return_value = {
        "checkpoint_id": "cp-001",
        "version": 4,
        "session_id": "s-001",
        "type": "MANUAL",
        "created_at": "2026-06-01T10:05:00Z",
    }

    client.get_events.return_value = {
        "session_id": "s-001",
        "events": [
            {
                "event_id": "ev-001",
                "sequence": 1,
                "event_type": "SESSION_STARTED",
                "event_level": "session",
                "timestamp": "2026-06-01T10:00:05Z",
                "producer": "cognitive-rt",
                "payload": {},
            }
        ],
        "total": 1,
        "has_more": False,
    }

    client.get_evidence.return_value = {
        "total": 1,
        "items": [
            {
                "id": "ev-abc",
                "session_id": "s-001",
                "type": "code_evidence",
                "status": "verified",
                "confidence": {"score": 0.85, "level": "high"},
                "content": "支付模块无分布式锁保护",
            }
        ],
    }

    client.get_evidence_detail.return_value = {
        "evidence": {
            "id": "ev-abc",
            "session_id": "s-001",
            "type": "code_evidence",
            "status": "verified",
        },
        "relations": [],
    }

    client.verify_evidence.return_value = {
        "evidence": {"id": "ev-abc", "status": "verified"},
        "previous_status": "discovered",
        "confidence_delta": 0.1,
    }

    client.get_dimensions.return_value = {
        "session_id": "s-001",
        "dimensions": {
            "completeness": {"status": "sufficient", "evidence_count": 5, "risk_level": "low"},
            "consistency": {"status": "in_progress", "evidence_count": 2, "risk_level": "medium"},
        },
        "completed_count": 1,
        "pending_count": 6,
    }

    client.get_checkpoints.return_value = {
        "session_id": "s-001",
        "total": 3,
        "items": [
            {
                "checkpoint_id": "cp-001",
                "version": 3,
                "type": "STEP_COMPLETE",
                "created_at": "2026-06-01T10:03:00Z",
                "state_summary": {},
            }
        ],
        "has_more": False,
    }

    client.get_checkpoint_version.return_value = {
        "checkpoint_id": "cp-001",
        "version": 3,
        "type": "STEP_COMPLETE",
        "created_at": "2026-06-01T10:03:00Z",
        "state_summary": {},
        "diff": {"added": [], "removed": [], "modified": []},
        "metadata": {"duration_ms": 1200},
    }

    client.list_sessions.return_value = {"sessions": []}

    client.restore_checkpoint.return_value = {
        "session_id": "s-001",
        "status": "RUNNING",
        "restored_from_version": 3,
        "state": {"context_usage": 45000, "current_step": 13, "current_phase": "ANALYSIS"},
    }

    client.get_session_wiki.return_value = {
        "id": "w-001",
        "session_id": "s-001",
        "project_id": "p-001",
        "revision": 2,
        "content": {"sections": {}},
        "entries": [],
        "frozen": False,
    }
    client.get_session_wiki_revisions.return_value = {
        "session_id": "s-001",
        "revisions": [],
    }

    client.get_trace.return_value = {
        "session_id": "s-001",
        "session_events": [],
        "steps": [],
    }

    client.get_knowledge.return_value = {
        "project_id": "p-001",
        "summaries": {
            "glossary": {"total": 5, "active": 4, "avg_confidence": 0.75},
        },
        "top_items": {},
    }

    client.search_knowledge.return_value = {
        "items": [
            {
                "id": "k-001",
                "knowledge_type": "glossary",
                "data": {"canonical_name": "points_engine"},
                "score": 0.92,
            }
        ],
        "total": 1,
    }

    client.get_knowledge_detail.return_value = {
        "id": "k-001",
        "knowledge_type": "glossary",
        "data": {"canonical_name": "points_engine", "definition": "积分计算引擎"},
        "freshness": "active",
        "confidence_score": 0.8,
    }

    client.update_knowledge.return_value = {
        "id": "k-001",
        "knowledge_type": "glossary",
        "data": {"canonical_name": "points_engine", "definition": "积分计算引擎 v2"},
    }

    client.deprecate_knowledge.return_value = {
        "id": "k-001",
        "knowledge_type": "constraint",
        "freshness": "deprecated",
    }

    client.get_graph_neighbors.return_value = {
        "center": {"type": "constraint", "id": "c-001"},
        "neighbors": [
            {"type": "risk", "id": "r-001", "relation_type": "VIOLATES", "confidence": 0.8}
        ],
        "total": 1,
    }

    client.get_graph_path.return_value = {
        "from": {"type": "risk", "id": "r-001"},
        "to": {"type": "incident", "id": "i-001"},
        "paths": [{"length": 2, "edges": []}],
        "found": True,
    }

    client.get_graph_subgraph.return_value = {
        "nodes": [{"type": "risk", "id": "r-001", "label": "并发扣减积分"}],
        "edges": [],
        "total_nodes": 1,
        "total_edges": 0,
    }

    client.generate_report.return_value = {
        "task_id": "t-001",
        "status": "pending",
        "estimated_duration_ms": 5000,
    }

    client.get_report_content.return_value = {
        "task_id": "t-001",
        "content": "# 邮箱登录需求分析\n\n邮箱登录正文",
    }

    client.get_report_status.return_value = {
        "task_id": "t-001",
        "status": "completed",
        "output_uri": "minio://reports/s-001/report.md",
        "format": "markdown",
        "size_bytes": 12345,
        "completed_at": "2026-06-01T10:05:00Z",
    }

    client.create_mcp_key.return_value = {
        "key_id": "k1",
        "raw_key": "rr_mcp_abc123",
        "name": "test",
        "scopes": ["read"],
    }

    client.list_mcp_keys.return_value = {
        "keys": [
            {
                "key_id": "k1",
                "name": "test",
                "user_id": "u-001",
                "project_id": "11111111-1111-1111-1111-111111111111",
                "role": "pm",
            }
        ]
    }

    client.revoke_mcp_key.return_value = {"key_id": "k1", "revoked": True}

    client.get_mcp_audit.return_value = {"entries": [], "total": 0}

    client.get_mcp_config.return_value = {"mcp_running": True, "mcp_port": 9000}

    return client


@pytest.fixture()
def mock_knowledge():
    """knowledge-service 客户端 AsyncMock（BFF 知识域代理）。"""
    from services.api import knowledge_proxy

    node = {
        "node_id": "k-001",
        "project_id": "11111111-1111-1111-1111-111111111111",
        "type": "Glossary",
        "title": "积分计算引擎",
        "content": "积分计算引擎 v2",
        "properties": {"term": "积分", "definition": "积分计算引擎"},
        "tags": ["domain"],
        "source": {"origin": "user", "evidence_id": "ev-1"},
        "status": "approved",
        "freshness": "active",
        "confidence_score": 0.8,
        "version": 1,
        "created_at": "2026-06-01T10:00:00+00:00",
        "vector_ready": True,
    }
    k = AsyncMock()
    k.list_nodes.return_value = {"items": [node], "total": 1, "has_more": False}
    k.search.return_value = {
        "fused": [
            {
                "node_id": "k-001",
                "title": "积分计算引擎",
                "content": "积分计算引擎 v2",
                "node_type": "Glossary",
                "score": 0.92,
                "vector_score": 0.92,
                "vector_ready": True,
                "source": "fused",
                "rank_score": 0.03,
                "rank_score_kind": "rrf",
                "score_kind": "vector",
                "confidence_score": 0.8,
                "properties": {"term": "积分"},
                "tags": ["domain"],
            }
        ],
        "degraded": False,
        "query_terms": ["积分"],
        "candidates_total": 1,
    }
    k.get_node.return_value = node
    k.archive_node.return_value = {
        **node,
        "status": "archived",
        "freshness": "deprecated",
        "is_deleted": True,
    }
    k.submit.return_value = {
        "batch_id": "b-001",
        "status": "pending_review",
        "decision": None,
        "created": [],
    }
    k.stats.return_value = {
        "project_id": "p-001",
        "total": 3,
        "approved": 3,
        "archived": 0,
        "by_type": {"Glossary": 3},
        "by_freshness": {"active": 3},
    }
    k.stats_batch.return_value = {
        "stats": {"p-001": {"approved": 3, "total": 3, "by_freshness": {"active": 3}}}
    }
    k.query_audit.return_value = {
        "items": [
            {
                "id": "a-1",
                "actor": "u-001",
                "action": "archive",
                "target_type": "node",
                "target_id": "k-001",
                "project_id": "p-001",
                "detail": {"node_type": "Constraint", "reason": "deprecated"},
                "created_at": "2026-06-01T10:05:00+00:00",
            }
        ],
        "total": 1,
    }
    k.get_profile.return_value = {"profile": None}
    k.put_profile.return_value = {
        "batch_id": "b-prof",
        "status": "pending_review",
        "decision": None,
    }
    k.graph_neighbors.return_value = {
        "project_id": "p-001",
        "node_id": "c-001",
        "items": [
            {
                "node_id": "r-001",
                "title": "并发风险",
                "type": "Risk",
                "edge_types": ["violates"],
                "depth": 1,
            }
        ],
        "total": 1,
    }
    k.graph_path.return_value = {
        "project_id": "p-001",
        "from_id": "r-001",
        "to_id": "i-001",
        "paths": [{"length": 2, "nodes": [], "edges": []}],
        "total": 1,
    }
    k.graph_subgraph.return_value = {
        "project_id": "p-001",
        "node_id": "c-001",
        "nodes": [{"node_id": "r-001", "type": "Risk", "title": "并发风险"}],
        "edges": [],
        "truncated": False,
    }
    k.get_overview.return_value = {
        "project_id": "11111111-1111-1111-1111-111111111111",
        "nodes": {
            "total": 3,
            "approved": 3,
            "archived": 0,
            "by_type": {"Glossary": 3},
            "by_freshness": {"active": 3},
            "by_module": {"auth": 2},
        },
        "edges": {"total": 1, "by_type": {"relates_to": 1}},
        "embeddings": {"ready": 3, "missing": 0, "total": 3, "ready_ratio": 1.0},
        "quality": {
            "total_nodes": 3,
            "total_edges": 1,
            "orphan_nodes": 1,
            "orphan_node_ids": ["n-3"],
            "duplicate_groups_count": 0,
            "duplicate_node_count": 0,
            "duplicate_groups": [],
            "connected_components": 2,
        },
        "pending": {"batches": 0, "by_batch_type": {}},
        "health": {"database": True, "embedding": {"ok": True}},
        "recent_changes": [],
    }
    k.graph_overview.return_value = {
        "project_id": "11111111-1111-1111-1111-111111111111",
        "nodes": [
            {
                "node_id": "r-001",
                "project_id": "11111111-1111-1111-1111-111111111111",
                "type": "Requirement",
                "title": "登录需求",
                "properties": {"module": "auth"},
                "tags": ["requirement"],
                "source": {},
                "status": "approved",
                "freshness": "active",
                "confidence_score": 0.85,
                "version": 1,
                "created_at": "2026-06-01T10:00:00+00:00",
                "vector_ready": True,
                "content_preview": "登录需求正文",
            }
        ],
        "edges": [
            {"source": "r-001", "target": "c-001", "edge_type": "implements", "properties": {}}
        ],
        "total": 1,
        "limit": 300,
        "offset": 0,
        "has_more": False,
    }
    k.graph_explorer.return_value = {
        "project_id": "11111111-1111-1111-1111-111111111111",
        "nodes": [
            {
                "node_id": "r-001",
                "project_id": "11111111-1111-1111-1111-111111111111",
                "type": "Requirement",
                "title": "登录需求",
                "properties": {"module": "auth"},
                "tags": ["requirement"],
                "source": {},
                "status": "approved",
                "freshness": "active",
                "confidence_score": 0.85,
                "version": 1,
                "created_at": "2026-06-01T10:00:00+00:00",
                "vector_ready": True,
                "content_preview": "登录需求正文",
            }
        ],
        "edges": [
            {"source": "r-001", "target": "c-001", "edge_type": "implements", "properties": {}}
        ],
        "total": 1,
        "returned": 1,
        "limit": 5000,
        "max_nodes": 5000,
        "truncated": False,
    }
    k.graph_tree.return_value = {
        "project_id": "11111111-1111-1111-1111-111111111111",
        "requirements": [
            {
                "node_id": "r-001",
                "type": "Requirement",
                "title": "登录需求",
                "properties": {},
                "tags": [],
                "source": {},
                "status": "approved",
                "freshness": "active",
                "confidence_score": 0.85,
                "version": 1,
                "created_at": "2026-06-01T10:00:00+00:00",
                "vector_ready": True,
                "content_preview": "登录需求正文",
            }
        ],
        "assets": [
            {
                "node_id": "c-001",
                "type": "CodeSnippet",
                "title": "LoginService",
                "properties": {},
                "tags": [],
                "source": {},
                "status": "approved",
                "freshness": "active",
                "confidence_score": 0.85,
                "version": 1,
                "created_at": "2026-06-01T10:00:00+00:00",
                "vector_ready": True,
                "content_preview": "登录服务实现",
            }
        ],
        "links": [
            {"source": "r-001", "target": "c-001", "edge_type": "implements", "properties": {}}
        ],
        "total": 1,
        "limit": 100,
        "offset": 0,
        "has_more": False,
    }
    k.list_reindex.return_value = {"items": [], "limit": 50, "offset": 0}
    k.create_reindex.return_value = {
        "task_id": "t-001",
        "project_id": "11111111-1111-1111-1111-111111111111",
        "reused": False,
    }
    k.list_pending.return_value = {
        "batches": [
            {
                "batch_id": "b-001",
                "project_id": "11111111-1111-1111-1111-111111111111",
                "status": "pending_review",
                "conflict": {"has_conflict": True, "conflicting_count": 1},
                "duplicates": {"same_title_pending": 0, "same_title_approved": False},
            }
        ],
        "total": 1,
        "returned": 1,
        "summary": {"pending_total": 1, "conflict_pending": 1},
    }
    k.get_batch.return_value = {
        "batch_id": "b-001",
        "project_id": "11111111-1111-1111-1111-111111111111",
        "status": "pending_review",
        "items": [],
        "conflict_hint": {"has_conflict": True, "details": []},
    }
    k.approve.return_value = {
        "batch_id": "b-001",
        "status": "approved",
        "created": [{"node_id": "k-new", "node_type": "Glossary"}],
    }
    k.reject.return_value = {
        "batch_id": "b-001",
        "status": "rejected",
        "review_comment": "证据不足",
    }
    k.process_batch_ids.return_value = {
        "action": "approve",
        "processed": 1,
        "items": [{"batch_id": "b-001", "status": "approved"}],
    }
    k.verify_node.return_value = {
        **node,
        "confidence_score": 0.85,
        "freshness": "active",
        "version": 2,
        "quality": {"verification_count": 1, "last_verified_at": "2026-06-02T00:00:00+00:00"},
    }
    k.archive_project_knowledge.return_value = {
        "project_id": "11111111-1111-1111-1111-111111111111",
        "archived": 3,
        "node_ids": [],
    }
    k.list_node_revisions.return_value = {
        "node_id": "k-001",
        "total": 2,
        "limit": 50,
        "offset": 0,
        "items": [
            {
                "version": 2,
                "action": "update",
                "title": "积分计算引擎",
                "content": "v2",
                "content_truncated": False,
            }
        ],
    }
    k.get_node_revision.return_value = {
        "node_id": "k-001",
        "version": 1,
        "action": "create",
        "title": "积分计算引擎",
        "content": "v1",
        "content_truncated": False,
    }
    k.restore_node_revision.return_value = {
        **node,
        "version": 3,
        "content": "v1",
    }
    k.close = AsyncMock()
    k._original = knowledge_proxy.knowledge_client
    return k


@pytest.fixture()
def client(mock_client, mock_knowledge):
    """通过 dependency_overrides 注入 mock，同时替换模块级 service_client / knowledge_client。"""
    import services.api.app as app_module
    from services.api import knowledge_proxy
    from services.api.app import app, get_current_user

    app.dependency_overrides[get_current_user] = lambda: VALID_USER
    app_module.service_client = mock_client
    original_knowledge = knowledge_proxy.knowledge_client
    knowledge_proxy.knowledge_client = mock_knowledge

    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    knowledge_proxy.knowledge_client = original_knowledge

    app.dependency_overrides.clear()
    app_module.service_client = app_module.ServiceClient()


@pytest.fixture()
def admin_client(mock_client, mock_knowledge):
    """管理员身份 client（系统设置 / MCP 管理等仅管理员接口测试用）。"""
    import services.api.app as app_module
    from services.api import knowledge_proxy
    from services.api.app import app, get_current_user

    app.dependency_overrides[get_current_user] = lambda: ADMIN_USER
    app_module.service_client = mock_client
    original_knowledge = knowledge_proxy.knowledge_client
    knowledge_proxy.knowledge_client = mock_knowledge
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    knowledge_proxy.knowledge_client = original_knowledge
    app.dependency_overrides.clear()
    app_module.service_client = app_module.ServiceClient()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestHealth
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


class TestHealth:
    def test_health(self, client: TestClient):
        resp = client.get("/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["service"] == "api"


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestAuthMiddleware
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


class TestAuthMiddleware:
    def test_missing_token_returns_401(self, mock_client):
        import services.api.app as app_module
        from services.api.app import app, get_current_user

        app.dependency_overrides.clear()
        app_module.service_client = mock_client

        with TestClient(app, raise_server_exceptions=False) as c:
            resp = c.get("/api/v2/sessions/s-001")
            assert resp.status_code == 401

        app.dependency_overrides[get_current_user] = lambda: VALID_USER

    def test_invalid_token_returns_401(self, mock_client):
        import services.api.app as app_module
        from services.api.app import app, get_current_user

        mock_client.verify_token.return_value = {"valid": False, "error": "expired"}
        app.dependency_overrides.clear()
        app_module.service_client = mock_client

        with TestClient(app, raise_server_exceptions=False) as c:
            resp = c.get(
                "/api/v2/sessions/s-001",
                headers={"Authorization": "Bearer bad-token"},
            )
            assert resp.status_code == 401

        app.dependency_overrides[get_current_user] = lambda: VALID_USER
        mock_client.verify_token.return_value = {"valid": True, "user": VALID_USER}

    def test_valid_token_passes(self, client: TestClient):
        resp = client.get("/api/v2/sessions/s-001", headers=AUTH_HEADER)
        assert resp.status_code == 200

    def test_token_content_not_leaked(self, mock_client):
        import services.api.app as app_module
        from services.api.app import app, get_current_user

        mock_client.verify_token.return_value = {"valid": False, "error": "expired"}
        app.dependency_overrides.clear()
        app_module.service_client = mock_client

        with TestClient(app, raise_server_exceptions=False) as c:
            resp = c.get(
                "/api/v2/sessions/s-001",
                headers={"Authorization": "Bearer secret-token-value"},
            )
            assert "secret-token-value" not in resp.text

        app.dependency_overrides[get_current_user] = lambda: VALID_USER
        mock_client.verify_token.return_value = {"valid": True, "user": VALID_USER}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestSessionRoutes
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


class TestSessionRoutes:
    def test_create_session(self, mock_client: AsyncMock, client: TestClient):
        resp = client.post(
            "/api/v2/sessions",
            json={"project_id": "p-001"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["session_id"] == "s-001"
        assert body["status"] == "READY"
        mock_client.create_session.assert_called_once()

    def test_create_session_forwards_requirement_depth_and_user(
        self, mock_client: AsyncMock, client: TestClient
    ):
        requirement = "实现邮箱登录并限制连续失败次数"
        resp = client.post(
            "/api/v2/sessions",
            json={
                "project_id": "p-001",
                "requirement_text": requirement,
                "config": {"depth": "quick"},
            },
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 201
        args = mock_client.create_session.call_args.args
        assert args[0] == "p-001"
        assert args[1] == requirement
        assert args[2] == {"depth": "quick"}
        assert args[3] == VALID_USER["user_id"]

    def test_start_session_forwards_optional_overrides(
        self, mock_client: AsyncMock, client: TestClient
    ):
        override_text = "覆盖后的需求文本"
        resp = client.post(
            "/api/v2/sessions/s-001/start",
            json={"requirement_text": override_text, "config": {"depth": "deep"}},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        args = mock_client.start_session.call_args.args
        assert args[0] == "s-001"
        assert args[1] is None
        assert args[2] == override_text
        assert args[3] == {"depth": "deep"}

        mock_client.start_session.reset_mock()
        resp = client.post(
            "/api/v2/sessions/s-001/start",
            json={},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        args = mock_client.start_session.call_args.args
        assert args[2] is None
        assert args[3] is None

    def test_list_sessions_forwards_project_id(self, mock_client: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/sessions?project_id=p-001&status=COMPLETED&limit=10",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        assert resp.json() == {"sessions": []}
        kwargs = mock_client.list_sessions.call_args.kwargs
        assert kwargs["project_id"] == "p-001"
        assert kwargs["status"] == "COMPLETED"
        assert kwargs["limit"] == 10
        assert kwargs["jwt"] == VALID_TOKEN

    def test_get_session(self, mock_client: AsyncMock, client: TestClient):
        resp = client.get("/api/v2/sessions/s-001", headers=AUTH_HEADER)
        assert resp.status_code == 200
        body = resp.json()
        assert body["session_id"] == "s-001"
        assert body["status"] == "RUNNING"
        mock_client.get_session.assert_called_once()
        args = mock_client.get_session.call_args[0]
        assert args[0] == "s-001"

    def test_start_session(self, mock_client: AsyncMock, client: TestClient):
        resp = client.post(
            "/api/v2/sessions/s-001/start",
            json={},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "RUNNING"
        mock_client.start_session.assert_called_once()
        args = mock_client.start_session.call_args[0]
        assert args[0] == "s-001"
        assert args[1] is None

    def test_cancel_session(self, mock_client: AsyncMock, client: TestClient):
        resp = client.post(
            "/api/v2/sessions/s-001/cancel",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 202
        assert resp.json()["status"] == "CANCELLING"
        mock_client.cancel_session.assert_called_once()

    def test_create_checkpoint(self, mock_client: AsyncMock, client: TestClient):
        resp = client.post(
            "/api/v2/sessions/s-001/checkpoint",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["checkpoint_id"] == "cp-001"
        assert body["version"] == 4
        mock_client.create_checkpoint.assert_called_once()

    def test_get_events(self, mock_client: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/sessions/s-001/events?limit=50",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["session_id"] == "s-001"
        assert len(body["events"]) == 1
        mock_client.get_events.assert_called_once()
        args = mock_client.get_events.call_args[0]
        assert args[0] == "s-001"
        assert args[1]["limit"] == 50

    def test_websocket_denies_unauthorized_session(self, client: TestClient):
        from starlette.websockets import WebSocketDisconnect

        with (
            patch(
                "reqradar.infrastructure.auth.decode_jwt_token",
                return_value={"sub": "u-001", "username": "tester"},
            ),
            pytest.raises(WebSocketDisconnect) as exc_info,
            client.websocket_connect("/api/v2/sessions/s-001/ws?token=%s" % VALID_TOKEN) as ws,
        ):
            ws.receive_json()
        assert exc_info.value.code == 4403


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestEvidenceRoutes
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


class TestEvidenceRoutes:
    def test_get_evidence(self, mock_client: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/sessions/s-001/evidence",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["id"] == "ev-abc"
        mock_client.get_evidence.assert_called_once()

    def test_get_evidence_detail(self, mock_client: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/sessions/s-001/evidence/ev-abc",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["evidence"]["id"] == "ev-abc"
        assert body["relations"] == []
        mock_client.get_evidence_detail.assert_called_once()
        args = mock_client.get_evidence_detail.call_args[0]
        assert args[0] == "s-001"
        assert args[1] == "ev-abc"

    def test_verify_evidence(self, mock_client: AsyncMock, client: TestClient):
        resp = client.post(
            "/api/v2/sessions/s-001/evidence/ev-abc/verify",
            json={"verified_by": "auto"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["previous_status"] == "discovered"
        assert body["confidence_delta"] == 0.1
        mock_client.verify_evidence.assert_called_once()
        args = mock_client.verify_evidence.call_args[0]
        assert args[0] == "s-001"
        assert args[1] == "ev-abc"
        assert args[2] == "auto"


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestDimensionRoutes
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


class TestDimensionRoutes:
    def test_get_dimensions(self, mock_client: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/sessions/s-001/dimensions",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["session_id"] == "s-001"
        assert "completeness" in body["dimensions"]
        assert body["completed_count"] == 1
        mock_client.get_dimensions.assert_called_once()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestCheckpointRoutes
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


class TestCheckpointRoutes:
    def test_get_checkpoints(self, mock_client: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/sessions/s-001/checkpoints",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["session_id"] == "s-001"
        assert body["total"] == 3
        mock_client.get_checkpoints.assert_called_once()

    def test_get_checkpoint_version(self, mock_client: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/sessions/s-001/checkpoints/3",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["version"] == 3
        assert body["checkpoint_id"] == "cp-001"
        mock_client.get_checkpoint_version.assert_called_once()

    def test_restore_checkpoint(self, mock_client: AsyncMock, client: TestClient):
        resp = client.post(
            "/api/v2/sessions/s-001/checkpoints/3/restore",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "RUNNING"
        assert body["restored_from_version"] == 3
        mock_client.restore_checkpoint.assert_called_once()

    def test_get_session_wiki_readonly(self, mock_client: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/sessions/s-001/wiki",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["revision"] == 2
        assert body["frozen"] is False
        mock_client.get_session_wiki.assert_called_once()

    def test_get_session_wiki_revisions(self, mock_client: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/sessions/s-001/wiki/revisions",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        assert resp.json()["revisions"] == []
        mock_client.get_session_wiki_revisions.assert_called_once()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestKnowledgeRoutes
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


class TestKnowledgeRoutes:
    def test_get_knowledge(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/knowledge",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["project_id"] == "11111111-1111-1111-1111-111111111111"
        assert body["items"][0]["knowledge_id"] == "k-001"
        assert body["items"][0]["knowledge_type"] == "Glossary"
        assert "Glossary" in body["summaries"]
        mock_knowledge.list_nodes.assert_called_once()
        call_params = mock_knowledge.list_nodes.call_args.kwargs["params"]
        assert call_params["project_id"] == "11111111-1111-1111-1111-111111111111"

    def test_search_knowledge(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.post(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/knowledge",
            json={"query": "支付模块并发风险"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["knowledge_type"] == "Glossary"
        assert body["items"][0]["rank_score_kind"] == "rrf"
        assert body["degraded"] is False
        mock_knowledge.search.assert_called_once()

    def test_get_knowledge_detail(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/knowledge/k-001?knowledge_type=glossary",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["id"] == "k-001"
        assert body["knowledge_type"] == "Glossary"
        mock_knowledge.get_node.assert_called_once()

    def test_update_knowledge(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.put(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/knowledge/k-001",
            json={
                "knowledge_type": "glossary",
                "patch": {"definition": "积分计算引擎 v2"},
            },
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["data"]["definition"] == "积分计算引擎 v2"
        assert body["status"] == "pending_review"
        mock_knowledge.submit.assert_called_once()

    def test_update_knowledge_separates_content_title_tags_from_properties(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        resp = client.put(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/knowledge/k-001",
            json={
                "knowledge_type": "glossary",
                "patch": {
                    "title": "积分引擎",
                    "content": "更新后的正文",
                    "tags": ["domain", "v2"],
                    "definition": "新定义",
                },
            },
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        item = mock_knowledge.submit.call_args.kwargs["items"][0]
        assert item["payload"]["title"] == "积分引擎"
        assert item["payload"]["content"] == "更新后的正文"
        assert item["payload"]["tags"] == ["domain", "v2"]
        props = item["payload"]["properties"]
        assert props["definition"] == "新定义"
        assert props["term"] == "积分"
        for key in ("title", "content", "tags", "topic"):
            assert key not in props

    def test_deprecate_knowledge(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.post(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/knowledge/k-001/deprecate",
            json={"knowledge_type": "constraint", "reason": "该约束已不适用于新架构"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["freshness"] == "deprecated"
        mock_knowledge.archive_node.assert_called_once()
        assert mock_knowledge.archive_node.call_args.kwargs["freshness"] == "deprecated"

    def test_knowledge_changelog(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/knowledge/changelog?knowledge_type=constraint",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["knowledge_id"] == "k-001"
        assert body["items"][0]["change_type"] == "archive"
        mock_knowledge.query_audit.assert_called_once()
        params = mock_knowledge.query_audit.call_args.kwargs["params"]
        assert params["node_type"] == "Constraint"

    def test_get_knowledge_profile(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/knowledge/profile",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        assert resp.json()["profile"] is None

    def test_knowledge_changelog_scope_all_forwards_filters(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        resp = client.get(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/knowledge/changelog"
            "?scope=all&actor=u-001&change_type=archive&limit=20",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["items"][0]["target_type"] == "node"
        params = mock_knowledge.query_audit.call_args.kwargs["params"]
        assert "target_type" not in params
        assert params["actor"] == "u-001"
        assert params["action"] == "archive"
        assert params["limit"] == 20

    def test_knowledge_overview_and_reindex(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/knowledge/overview",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        assert resp.json()["nodes"]["total"] == 3
        assert resp.json()["embeddings"]["ready"] == 3

        resp = client.get(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/knowledge/reindex",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        mock_knowledge.list_reindex.assert_called_once()

        resp = client.post(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/knowledge/reindex",
            json={"node_ids": ["k-001"], "batch_size": 10},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 201
        assert resp.json()["task_id"] == "t-001"
        kwargs = mock_knowledge.create_reindex.call_args.kwargs
        assert kwargs["node_ids"] == ["k-001"]
        assert kwargs["batch_size"] == 10

        resp = client.post(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/knowledge/reindex",
            json={"node_ids": "not-list"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 422


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestGraphRoutes
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


class TestGraphRoutes:
    def test_get_neighbors(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/graph/neighbors?node_id=c-001&relation_type=violates",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["neighbors"][0]["type"] == "risk"
        mock_knowledge.graph_neighbors.assert_called_once()
        assert mock_knowledge.graph_neighbors.call_args.kwargs["edge_type"] == "violates"

    def test_get_path(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/graph/path?from_id=r-001&to_id=i-001",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["found"] is True
        assert len(body["paths"]) == 1
        mock_knowledge.graph_path.assert_called_once()

    def test_get_subgraph(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/graph/subgraph?node_id=c-001",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_nodes"] == 1
        mock_knowledge.graph_subgraph.assert_called_once()

    def test_get_graph_overview_and_tree(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/graph"
            "?node_types=requirement&freshness=active&q=登录&limit=100&offset=0",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["nodes"][0]["knowledge_type"] == "Requirement"
        assert body["nodes"][0]["content_preview"] == "登录需求正文"
        assert body["edges"][0]["edge_type"] == "implements"
        kwargs = mock_knowledge.graph_overview.call_args.kwargs
        assert kwargs["node_types"] == ["Requirement"]
        assert kwargs["freshness"] == "active"
        assert kwargs["q"] == "登录"

        explorer_resp = client.get(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/graph/explorer?status=all",
            headers=AUTH_HEADER,
        )
        assert explorer_resp.status_code == 200
        explorer = explorer_resp.json()
        assert explorer["total"] == 1
        assert explorer["returned"] == 1
        assert explorer["truncated"] is False
        assert explorer["nodes"][0]["knowledge_type"] == "Requirement"
        assert explorer["edges"][0]["edge_type"] == "implements"
        assert mock_knowledge.graph_explorer.call_args.kwargs["status"] == "all"

        resp = client.get(
            "/api/v2/projects/11111111-1111-1111-1111-111111111111/graph/tree?q=登录&limit=50",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        tree = resp.json()
        assert tree["requirements"][0]["knowledge_type"] == "Requirement"
        assert tree["assets"][0]["knowledge_type"] == "CodeSnippet"
        assert tree["links"][0]["edge_type"] == "implements"
        assert mock_knowledge.graph_tree.call_args.kwargs["q"] == "登录"


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestTraceRoutes
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


class TestTraceRoutes:
    def test_get_trace(self, mock_client: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/sessions/s-001/trace",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["session_id"] == "s-001"
        assert "steps" in body
        mock_client.get_trace.assert_called_once()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestReportRoutes
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


class TestReportRoutes:
    def test_generate_report(self, mock_client: AsyncMock, client: TestClient):
        mock_client.get_session.return_value = {
            "session_id": "s-001",
            "project_id": "p-001",
            "status": "COMPLETED",
        }
        resp = client.post(
            "/api/v2/reports/generate",
            json={"session_id": "s-001"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 202
        body = resp.json()
        assert body["task_id"] == "t-001"
        assert body["status"] == "pending"
        mock_client.generate_report.assert_called_once()
        args = mock_client.generate_report.call_args[0]
        assert args[0] == "s-001"

    def test_generate_report_rejects_running_session(
        self, mock_client: AsyncMock, client: TestClient
    ):
        resp = client.post(
            "/api/v2/reports/generate",
            json={"session_id": "s-001"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"]["code"] == "SESSION_NOT_TERMINAL"
        mock_client.generate_report.assert_not_called()

    def test_report_content_proxy(self, mock_client: AsyncMock, admin_client: TestClient):
        resp = admin_client.get(
            "/api/v2/reports/t-001/content",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["task_id"] == "t-001"
        assert "邮箱登录需求分析" in body["content"]
        mock_client.get_report_content.assert_called_once()
        args = mock_client.get_report_content.call_args.args
        assert args[0] == "t-001"

    def test_report_status(self, mock_client: AsyncMock, admin_client: TestClient):
        resp = admin_client.get(
            "/api/v2/reports/t-001/status",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["task_id"] == "t-001"
        assert body["status"] == "completed"
        mock_client.get_report_status.assert_called_once()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestInternalKeyInjection
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


class TestInternalKeyInjection:
    def test_verify_token_called_with_token(self, mock_client: AsyncMock):
        import services.api.app as app_module
        from services.api.app import app, get_current_user

        app.dependency_overrides.clear()
        mock_client.verify_token.return_value = {"valid": True, "user": VALID_USER}
        app_module.service_client = mock_client

        with TestClient(app, raise_server_exceptions=False) as c:
            c.get("/api/v2/sessions/s-001", headers=AUTH_HEADER)
            mock_client.verify_token.assert_called_once_with(VALID_TOKEN)

        app.dependency_overrides[get_current_user] = lambda: VALID_USER

    def test_jwt_forwarded_to_downstream(self, mock_client: AsyncMock, client: TestClient):
        client.get("/api/v2/sessions/s-001", headers=AUTH_HEADER)
        mock_client.get_session.assert_called_once()
        args = mock_client.get_session.call_args[0]
        assert len(args) >= 2
        assert args[1] == VALID_TOKEN


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestNoDatabaseAccess
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


class TestNoDatabaseAccess:
    def test_knowledge_proxy_does_not_import_sqlalchemy(self):
        """知识域代理不得直接访问数据库（统一走 knowledge-service 内部 API）。"""
        api_dir = Path(__file__).resolve().parents[3] / "services" / "api"
        for filename in ("knowledge_proxy.py", "client.py"):
            py_file = api_dir / filename
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert "sqlalchemy" not in alias.name.lower()
                elif isinstance(node, ast.ImportFrom) and node.module:
                    assert "sqlalchemy" not in node.module.lower()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestMCPProxyRoutes
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


class TestMCPProxyRoutes:
    """BFF MCP 管理代理路由测试。"""

    def test_create_mcp_key(self, mock_client: AsyncMock, client: TestClient):
        resp = client.post(
            "/api/v2/mcp/keys",
            json={
                "name": "test",
                "project_id": "11111111-1111-1111-1111-111111111111",
            },
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["key_id"] == "k1"
        assert body["raw_key"] == "rr_mcp_abc123"
        mock_client.create_mcp_key.assert_called_once()
        call_kwargs = mock_client.create_mcp_key.call_args.kwargs
        assert call_kwargs["project_id"] == "11111111-1111-1111-1111-111111111111"
        assert call_kwargs["user_id"] == "u-001"
        assert call_kwargs["role"] == "dev"
        assert call_kwargs["scopes"] == ["read"]

    def test_create_mcp_key_honors_requested_role_for_admin_user(
        self, mock_client: AsyncMock, client: TestClient
    ):
        admin_user = dict(VALID_USER, role="admin", is_superuser=True)
        mock_client.verify_token.return_value = {"valid": True, "user": admin_user}
        resp = client.post(
            "/api/v2/mcp/keys",
            json={
                "name": "ci-pm-key",
                "project_id": "11111111-1111-1111-1111-111111111111",
                "role": "pm",
                "scopes": ["read"],
            },
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 201, resp.text
        call_kwargs = mock_client.create_mcp_key.call_args.kwargs
        assert call_kwargs["role"] == "pm"
        assert call_kwargs["scopes"] == ["read"]

    def test_create_mcp_key_rejects_admin_scope_with_non_admin_role(
        self, mock_client: AsyncMock, client: TestClient
    ):
        resp = client.post(
            "/api/v2/mcp/keys",
            json={
                "name": "bad-scope",
                "project_id": "11111111-1111-1111-1111-111111111111",
                "role": "pm",
                "scopes": ["read", "admin"],
            },
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 400
        mock_client.create_mcp_key.assert_not_called()

    def test_create_mcp_key_requires_project_id(self, mock_client: AsyncMock, client: TestClient):
        resp = client.post(
            "/api/v2/mcp/keys",
            json={"name": "test"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 400
        mock_client.create_mcp_key.assert_not_called()

    def test_list_mcp_keys(self, mock_client: AsyncMock, admin_client: TestClient):
        resp = admin_client.get(
            "/api/v2/mcp/keys",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["keys"]) == 1
        assert body["keys"][0]["key_id"] == "k1"
        mock_client.list_mcp_keys.assert_called_once()

    def test_revoke_mcp_key(self, mock_client: AsyncMock, client: TestClient):
        resp = client.post(
            "/api/v2/mcp/keys/k1/revoke",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["key_id"] == "k1"
        assert body["revoked"] is True
        mock_client.revoke_mcp_key.assert_called_once()

    def test_get_mcp_audit(self, mock_client: AsyncMock, admin_client: TestClient):
        resp = admin_client.get(
            "/api/v2/mcp/audit",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["entries"] == []
        assert body["total"] == 0
        mock_client.get_mcp_audit.assert_called_once()

    def test_get_mcp_config(self, mock_client: AsyncMock, admin_client: TestClient):
        resp = admin_client.get(
            "/api/v2/mcp/config",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["mcp_running"] is True
        assert body["mcp_port"] == 9000
        mock_client.get_mcp_config.assert_called_once()

    def test_rotate_mcp_key_owner(self, mock_client: AsyncMock, client: TestClient):
        mock_client.rotate_mcp_key.return_value = {
            "key_id": "k-new",
            "raw_key": "rr_mcp_new_secret",
            "name": "test",
            "role": "dev",
            "scopes": ["read"],
        }
        resp = client.post("/api/v2/mcp/keys/k1/rotate", headers=AUTH_HEADER)
        assert resp.status_code == 201
        assert resp.json()["raw_key"] == "rr_mcp_new_secret"
        mock_client.rotate_mcp_key.assert_awaited_once_with("k1", jwt=VALID_TOKEN)

    def test_mcp_tools_catalog(self, mock_client: AsyncMock, admin_client: TestClient):
        mock_client.get_mcp_tools.return_value = {
            "tools": [{"name": "search_knowledge", "deprecated": False}],
            "total": 1,
        }
        resp = admin_client.get("/api/v2/mcp/tools", headers=AUTH_HEADER)
        assert resp.status_code == 200
        assert resp.json()["total"] == 1
        mock_client.get_mcp_tools.assert_awaited_once()

    def test_mcp_monitor_endpoints(self, mock_client: AsyncMock, admin_client: TestClient):
        mock_client.get_mcp_monitor_overview.return_value = {"window": "6h", "current": {}}
        mock_client.get_mcp_monitor_search_performance.return_value = {
            "window": "6h",
            "slow_calls": [],
        }
        mock_client.get_mcp_monitor_recent.return_value = {"calls": []}

        resp = admin_client.get(
            "/api/v2/mcp/monitor/overview", params={"window": "6h"}, headers=AUTH_HEADER
        )
        assert resp.status_code == 200
        mock_client.get_mcp_monitor_overview.assert_awaited_once_with(window="6h", jwt=VALID_TOKEN)

        resp = admin_client.get(
            "/api/v2/mcp/monitor/search-performance",
            params={"window": "6h", "slow_limit": 10},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        mock_client.get_mcp_monitor_search_performance.assert_awaited_once_with(
            window="6h", slow_limit=10, jwt=VALID_TOKEN
        )

        resp = admin_client.get(
            "/api/v2/mcp/monitor/recent", params={"limit": 15}, headers=AUTH_HEADER
        )
        assert resp.status_code == 200
        mock_client.get_mcp_monitor_recent.assert_awaited_once_with(limit=15, jwt=VALID_TOKEN)

    def test_mcp_monitor_rejects_invalid_window(
        self, mock_client: AsyncMock, admin_client: TestClient
    ):
        resp = admin_client.get(
            "/api/v2/mcp/monitor/overview", params={"window": "7d"}, headers=AUTH_HEADER
        )
        assert resp.status_code == 400
        mock_client.get_mcp_monitor_overview.assert_not_called()

    def test_get_mcp_audit_forwards_filters(self, mock_client: AsyncMock, admin_client: TestClient):
        mock_client.get_mcp_audit.return_value = {
            "entries": [],
            "total": 0,
            "limit": 20,
            "offset": 20,
            "has_more": False,
        }
        resp = admin_client.get(
            "/api/v2/mcp/audit",
            params={
                "tool_name": "search_knowledge",
                "key_id": "k1",
                "outcome": "degraded",
                "request_id": "req-1",
                "q": "术语",
                "limit": 20,
                "offset": 20,
            },
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        kwargs = mock_client.get_mcp_audit.call_args.kwargs
        assert kwargs["tool_name"] == "search_knowledge"
        assert kwargs["key_id"] == "k1"
        assert kwargs["outcome"] == "degraded"
        assert kwargs["request_id"] == "req-1"
        assert kwargs["q"] == "术语"
        assert kwargs["limit"] == 20
        assert kwargs["offset"] == 20


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestSettingsRoutes
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


def _make_mock_http_client(mock_response: MagicMock | None = None, side_effect=None):
    """构造 mock httpx.AsyncClient，支持自定义响应或异常。

    async with httpx.AsyncClient(...) as http_client:
        resp = await http_client.post(...)
    """
    from unittest.mock import MagicMock

    mock_http_client = MagicMock()
    mock_http_client.__aenter__ = AsyncMock(return_value=mock_http_client)
    mock_http_client.__aexit__ = AsyncMock(return_value=None)
    if side_effect is not None:
        mock_http_client.post = AsyncMock(side_effect=side_effect)
    else:
        mock_http_client.post = AsyncMock(return_value=mock_response)
    return mock_http_client


class TestSettingsRoutes:
    """Settings 路由测试 — LLM 连接测试端点。"""

    def test_llm_test_success(self, admin_client: TestClient):
        """成功连接：返回 ok=True、message 和 latency_ms。"""
        from unittest.mock import MagicMock, patch

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = '{"choices": []}'

        mock_http_client = _make_mock_http_client(mock_response)

        with patch("services.api.app.httpx.AsyncClient", return_value=mock_http_client):
            resp = admin_client.post(
                "/api/v2/settings/llm/test",
                json={
                    "provider": "openai",
                    "base_url": "https://api.openai.com/v1",
                    "api_key": "sk-test",
                    "model": "gpt-4",
                },
                headers=AUTH_HEADER,
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["message"] == "连接成功"
        assert body["latency_ms"] >= 0
        # 验证下游请求 URL 拼接正确
        mock_http_client.post.assert_called_once()
        call_args = mock_http_client.post.call_args
        assert call_args[0][0] == "https://api.openai.com/v1/chat/completions"

    def test_llm_test_auth_failure(self, admin_client: TestClient):
        """下游返回 401：返回 ok=False，message="API Key 无效"。"""
        from unittest.mock import MagicMock, patch

        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_response.text = '{"error": {"message": "invalid api key"}}'

        mock_http_client = _make_mock_http_client(mock_response)

        with patch("services.api.app.httpx.AsyncClient", return_value=mock_http_client):
            resp = admin_client.post(
                "/api/v2/settings/llm/test",
                json={
                    "provider": "openai",
                    "base_url": "https://api.openai.com/v1",
                    "api_key": "sk-bad",
                    "model": "gpt-4",
                },
                headers=AUTH_HEADER,
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is False
        assert body["message"] == "API Key 无效"

    def test_llm_test_timeout(self, admin_client: TestClient):
        """连接超时：返回 ok=False，message="连接超时"。"""
        from unittest.mock import patch

        import httpx

        mock_http_client = _make_mock_http_client(side_effect=httpx.TimeoutException("timeout"))

        with patch("services.api.app.httpx.AsyncClient", return_value=mock_http_client):
            resp = admin_client.post(
                "/api/v2/settings/llm/test",
                json={
                    "provider": "openai",
                    "base_url": "https://api.openai.com/v1",
                    "api_key": "sk-test",
                    "model": "gpt-4",
                },
                headers=AUTH_HEADER,
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is False
        assert body["message"] == "连接超时"

    def test_llm_test_connect_error(self, admin_client: TestClient):
        """连接失败（ConnectError）：返回 ok=False，message="无法连接到目标服务"。"""
        from unittest.mock import patch

        import httpx

        mock_http_client = _make_mock_http_client(side_effect=httpx.ConnectError("refused"))

        with patch("services.api.app.httpx.AsyncClient", return_value=mock_http_client):
            resp = admin_client.post(
                "/api/v2/settings/llm/test",
                json={
                    "provider": "custom",
                    "base_url": "https://api.openai.com/v1",
                    "api_key": "sk-test",
                    "model": "gpt-4",
                },
                headers=AUTH_HEADER,
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is False
        assert body["message"] == "无法连接到目标服务"

    def test_llm_test_downstream_4xx(self, admin_client: TestClient):
        """下游返回 400：返回 ok=False，message 包含状态码和错误信息。"""
        from unittest.mock import MagicMock, patch

        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.text = '{"error": {"message": "model not found"}}'
        mock_response.json.return_value = {"error": {"message": "model not found"}}

        mock_http_client = _make_mock_http_client(mock_response)

        with patch("services.api.app.httpx.AsyncClient", return_value=mock_http_client):
            resp = admin_client.post(
                "/api/v2/settings/llm/test",
                json={
                    "provider": "openai",
                    "base_url": "https://api.openai.com/v1",
                    "api_key": "sk-test",
                    "model": "invalid-model",
                },
                headers=AUTH_HEADER,
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is False
        assert "400" in body["message"]
        assert "model not found" in body["message"]

    def test_llm_test_missing_token_returns_401(self, mock_client: AsyncMock):
        """未携带 JWT：返回 401（认证中间件拦截）。"""
        import services.api.app as app_module
        from services.api.app import app, get_current_user

        app.dependency_overrides.clear()
        app_module.service_client = mock_client

        with TestClient(app, raise_server_exceptions=False) as c:
            resp = c.post(
                "/api/v2/settings/llm/test",
                json={
                    "provider": "openai",
                    "base_url": "https://api.openai.com/v1",
                    "api_key": "sk-test",
                    "model": "gpt-4",
                },
            )
            assert resp.status_code == 401

        app.dependency_overrides[get_current_user] = lambda: VALID_USER

    def test_llm_test_base_url_trailing_slash(self, admin_client: TestClient):
        """base_url 末尾斜杠：拼接时去重，避免双斜杠。"""
        from unittest.mock import MagicMock, patch

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = '{"choices": []}'

        mock_http_client = _make_mock_http_client(mock_response)

        with patch("services.api.app.httpx.AsyncClient", return_value=mock_http_client):
            resp = admin_client.post(
                "/api/v2/settings/llm/test",
                json={
                    "provider": "openai",
                    "base_url": "https://api.openai.com/v1/",
                    "api_key": "sk-test",
                    "model": "gpt-4",
                },
                headers=AUTH_HEADER,
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        # 验证 URL 拼接去重了末尾斜杠
        call_args = mock_http_client.post.call_args
        assert call_args[0][0] == "https://api.openai.com/v1/chat/completions"


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TestKnowledgeApprovalRoutes — 审批队列/批量审批/人工验证 BFF 路由
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

PROJECT_ID = "11111111-1111-1111-1111-111111111111"


class TestKnowledgeApprovalRoutes:
    def test_list_pending(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.get(
            f"/api/v2/projects/{PROJECT_ID}/knowledge/pending",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["summary"]["conflict_pending"] == 1
        mock_knowledge.list_pending.assert_called_once()
        principal = mock_knowledge.list_pending.call_args.args[0]
        assert principal.role == "pm"
        assert str(next(iter(principal.project_scope))) == PROJECT_ID

    def test_get_batch(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.get(
            f"/api/v2/projects/{PROJECT_ID}/knowledge/batches/b-001",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        assert resp.json()["batch_id"] == "b-001"
        mock_knowledge.get_batch.assert_called_once()

    def test_get_batch_other_project_not_found(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.get(
            "/api/v2/projects/22222222-2222-2222-2222-222222222222/knowledge/batches/b-001",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 404

    def test_approve_batch(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.post(
            f"/api/v2/projects/{PROJECT_ID}/knowledge/batches/b-001/approve",
            json={"review_comment": "ok"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "approved"
        mock_knowledge.approve.assert_called_once()

    def test_reject_batch(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.post(
            f"/api/v2/projects/{PROJECT_ID}/knowledge/batches/b-001/reject",
            json={"review_comment": "证据不足"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "rejected"
        mock_knowledge.reject.assert_called_once()

    def test_process_batches(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.post(
            f"/api/v2/projects/{PROJECT_ID}/knowledge/batches/process",
            json={"action": "approve", "batch_ids": ["b-001"], "limit": 10},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        assert resp.json()["processed"] == 1
        mock_knowledge.process_batch_ids.assert_called_once()

    def test_process_batches_requires_ids(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.post(
            f"/api/v2/projects/{PROJECT_ID}/knowledge/batches/process",
            json={"action": "approve"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 400

    def test_verify_knowledge(self, mock_knowledge: AsyncMock, client: TestClient):
        resp = client.post(
            f"/api/v2/projects/{PROJECT_ID}/knowledge/k-001/verify",
            json={"note": "人工复核通过"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["confidence_score"] == 0.85
        assert body["quality"]["verification_count"] == 1
        mock_knowledge.verify_node.assert_called_once()

    def test_delete_project_archives_knowledge_first(
        self, mock_client: AsyncMock, mock_knowledge: AsyncMock, client: TestClient
    ):
        import uuid
        from types import SimpleNamespace

        import services.api.app as app_module
        from services.api.app import app, get_db_session

        fake_session = AsyncMock()
        fake_session.execute.return_value = SimpleNamespace(
            scalar_one_or_none=lambda: SimpleNamespace(id=uuid.UUID(PROJECT_ID), is_active=True)
        )
        fake_session.commit = AsyncMock()

        async def _override_db():
            yield fake_session

        app.dependency_overrides[get_db_session] = _override_db
        try:
            resp = client.delete(
                f"/api/v2/projects/{PROJECT_ID}",
                headers=AUTH_HEADER,
            )
        finally:
            app.dependency_overrides.pop(get_db_session, None)
        assert resp.status_code == 204
        mock_knowledge.archive_project_knowledge.assert_called_once()
        fake_session.commit.assert_awaited_once()
        assert app_module is not None


class TestSecurityAuthorization:
    """AUDIT-001/002/008/009/022 安全与授权回归。"""

    def test_normal_user_cannot_access_unowned_project_knowledge(
        self, client: TestClient, mock_knowledge: AsyncMock
    ):
        resp = client.get(
            "/api/v2/projects/33333333-3333-3333-3333-333333333333/knowledge",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 403
        mock_knowledge.list_nodes.assert_not_called()

    def test_normal_user_cannot_use_admin_settings_or_llm_test(self, client: TestClient):
        assert client.get("/api/v2/settings", headers=AUTH_HEADER).status_code == 403
        assert client.put("/api/v2/settings", json={}, headers=AUTH_HEADER).status_code == 403
        resp = client.post(
            "/api/v2/settings/llm/test",
            json={"base_url": "https://api.openai.com/v1", "api_key": "sk-x", "model": "gpt-4"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 403

    def test_normal_user_cannot_manage_mcp(self, client: TestClient, mock_client: AsyncMock):
        assert client.get("/api/v2/mcp/keys", headers=AUTH_HEADER).status_code == 403
        assert client.get("/api/v2/mcp/audit", headers=AUTH_HEADER).status_code == 403
        assert client.get("/api/v2/mcp/config", headers=AUTH_HEADER).status_code == 403
        assert client.get("/api/v2/mcp/tools", headers=AUTH_HEADER).status_code == 403
        assert client.get("/api/v2/mcp/monitor/overview", headers=AUTH_HEADER).status_code == 403
        assert (
            client.get("/api/v2/mcp/monitor/search-performance", headers=AUTH_HEADER).status_code
            == 403
        )
        assert client.get("/api/v2/mcp/monitor/recent", headers=AUTH_HEADER).status_code == 403
        assert client.post("/api/v2/mcp/restart", headers=AUTH_HEADER).status_code == 403
        mock_client.list_mcp_keys.assert_not_called()

    def test_normal_user_cannot_access_system_ops_outbox(self, client: TestClient):
        assert client.get("/api/v2/knowledge/outbox", headers=AUTH_HEADER).status_code == 403
        assert client.get("/api/v2/knowledge/outbox/stats", headers=AUTH_HEADER).status_code == 403
        assert (
            client.post(
                "/api/v2/knowledge/outbox/11111111-1111-1111-1111-111111111111/requeue",
                headers=AUTH_HEADER,
            ).status_code
            == 403
        )
        assert client.post("/api/v2/knowledge/outbox/cleanup", headers=AUTH_HEADER).status_code == 403

    def test_normal_user_cannot_reindex_unowned_project(
        self, client: TestClient, mock_knowledge: AsyncMock
    ):
        resp = client.get(
            "/api/v2/projects/33333333-3333-3333-3333-333333333333/knowledge/reindex",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 403
        resp = client.post(
            "/api/v2/projects/33333333-3333-3333-3333-333333333333/knowledge/reindex",
            json={"node_ids": ["n-1"]},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 403
        mock_knowledge.list_reindex.assert_not_called()
        mock_knowledge.create_reindex.assert_not_called()

    def test_revoke_other_users_key_forbidden(self, client: TestClient, mock_client: AsyncMock):
        mock_client.list_mcp_keys.return_value = {
            "keys": [
                {
                    "key_id": "k-other",
                    "user_id": "other-user",
                    "project_id": "33333333-3333-3333-3333-333333333333",
                }
            ]
        }
        resp = client.post("/api/v2/mcp/keys/k-other/revoke", headers=AUTH_HEADER)
        assert resp.status_code == 403
        mock_client.revoke_mcp_key.assert_not_called()

    def test_admin_llm_test_refuses_env_key_for_custom_url(
        self, admin_client: TestClient, monkeypatch
    ):
        from unittest.mock import patch

        monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
        monkeypatch.setenv("LLM_API_KEY", "sk-env-secret")
        with patch("services.api.app.httpx.AsyncClient") as mock_http:
            resp = admin_client.post(
                "/api/v2/settings/llm/test",
                json={
                    "base_url": "https://attacker.example/v1",
                    "api_key": "",
                    "model": "gpt-4",
                },
                headers=AUTH_HEADER,
            )
        assert resp.status_code == 200
        assert resp.json()["ok"] is False
        mock_http.assert_not_called()

    def test_admin_llm_test_blocks_private_base_url(self, admin_client: TestClient):
        resp = admin_client.post(
            "/api/v2/settings/llm/test",
            json={
                "base_url": "http://127.0.0.1:9999/v1",
                "api_key": "sk-test",
                "model": "gpt-4",
            },
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 400

    def test_delete_project_archive_failure_keeps_active(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        import uuid
        from types import SimpleNamespace

        from fastapi import HTTPException

        from services.api.app import app, get_db_session

        project = SimpleNamespace(id=uuid.UUID(PROJECT_ID), is_active=True, status="ready")
        fake_session = AsyncMock()
        fake_session.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: project)
        fake_session.commit = AsyncMock()

        async def _override_db():
            yield fake_session

        mock_knowledge.archive_project_knowledge.side_effect = HTTPException(
            status_code=503, detail="knowledge down"
        )
        app.dependency_overrides[get_db_session] = _override_db
        try:
            resp = client.delete(f"/api/v2/projects/{PROJECT_ID}", headers=AUTH_HEADER)
        finally:
            app.dependency_overrides.pop(get_db_session, None)
        assert resp.status_code == 503
        assert project.is_active is True
        assert project.status == "deactivating"
        fake_session.commit.assert_awaited_once()

    def test_create_local_project_rejected(self, client: TestClient, admin_client: TestClient):
        for http_client in (client, admin_client):
            resp = http_client.post(
                "/api/v2/projects",
                json={
                    "name": "legacy-local",
                    "source_type": "local",
                    "source_config": {"local_path": "/etc"},
                },
                headers=AUTH_HEADER,
            )
            assert resp.status_code == 400
            assert "本地目录导入暂不支持" in resp.text

    def test_create_local_source_rejected(self, client: TestClient):
        import uuid
        from types import SimpleNamespace

        from services.api.app import app, get_db_session

        project = SimpleNamespace(id=uuid.UUID(PROJECT_ID), name="p")
        fake_session = AsyncMock()
        fake_session.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: project)

        async def _override_db():
            yield fake_session

        app.dependency_overrides[get_db_session] = _override_db
        try:
            resp = client.post(
                f"/api/v2/projects/{PROJECT_ID}/sources",
                json={
                    "source_key": "local-src",
                    "source_type": "local",
                    "location": "/repos/demo",
                },
                headers=AUTH_HEADER,
            )
        finally:
            app.dependency_overrides.pop(get_db_session, None)
        assert resp.status_code == 400
        assert "本地目录数据源暂不支持" in resp.text


class TestProjectProfileRebuild:
    """无本地仓库的导入/知识型项目也应能重建画像与知识。"""

    @staticmethod
    def _knowledge_profile() -> dict:
        return {
            "profile": {
                "node_id": "kp-001",
                "type": "ProjectProfile",
                "title": "HIS 消息服务",
                "content": "# HIS 消息服务",
                "properties": {
                    "description": "医院消息推送服务",
                    "architecture": "Django REST Framework 分层架构",
                    "tech_stack": ["Python", "Django 3.1", "Celery", "MySQL 5.7"],
                    "conventions": "接口变更需同步知识库",
                },
            }
        }

    def test_rebuild_profile_without_repo_returns_empty_scan_with_warning(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        import uuid
        from types import SimpleNamespace

        from services.api.app import app, get_db_session

        project = SimpleNamespace(
            id=uuid.UUID(PROJECT_ID),
            name="HIS 消息服务",
            description="项目描述",
            repo_path=None,
            profile_data=None,
        )
        fake_session = AsyncMock()
        fake_session.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: project)
        fake_session.commit = AsyncMock()

        async def _override_db():
            yield fake_session

        mock_knowledge.get_profile.return_value = self._knowledge_profile()
        app.dependency_overrides[get_db_session] = _override_db
        try:
            resp = client.post(
                f"/api/v2/projects/{PROJECT_ID}/profile/rebuild", headers=AUTH_HEADER
            )
        finally:
            app.dependency_overrides.pop(get_db_session, None)

        assert resp.status_code == 200
        body = resp.json()
        scan = body["scan"]
        assert body["profile_data"] == scan
        assert scan["schema_version"] == 2
        assert scan["scan_meta"]["warnings"] == ["未配置代码仓库，已跳过仓库扫描"]
        assert "health" not in scan
        assert "llm_analysis" not in scan
        assert "llm_status" not in scan
        assert body["warnings"] == ["未配置代码仓库，已跳过仓库扫描"]
        assert project.profile_data == scan
        fake_session.commit.assert_awaited_once()

    def test_rebuild_knowledge_without_repo_persists_scan_only(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        import uuid
        from types import SimpleNamespace

        from services.api.app import app, get_db_session

        project = SimpleNamespace(
            id=uuid.UUID(PROJECT_ID),
            name="HIS 消息服务",
            description="项目描述",
            repo_path=None,
            profile_data=None,
        )
        fake_session = AsyncMock()
        fake_session.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: project)
        fake_session.commit = AsyncMock()

        async def _override_db():
            yield fake_session

        mock_knowledge.get_profile.return_value = self._knowledge_profile()
        app.dependency_overrides[get_db_session] = _override_db
        try:
            resp = client.post(
                f"/api/v2/projects/{PROJECT_ID}/knowledge/rebuild", headers=AUTH_HEADER
            )
        finally:
            app.dependency_overrides.pop(get_db_session, None)

        assert resp.status_code == 200
        assert resp.json()["batch_id"] == "b-001"
        mock_knowledge.submit.assert_awaited_once()
        assert project.profile_data is not None
        assert "health" not in project.profile_data
        assert "llm_analysis" not in project.profile_data
        assert project.profile_data["scan_meta"]["warnings"] == ["未配置代码仓库，已跳过仓库扫描"]
        fake_session.commit.assert_awaited_once()

    def test_get_profile_composes_scan_and_derived(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        import uuid
        from types import SimpleNamespace

        from services.api.app import app, get_db_session

        project = SimpleNamespace(
            id=uuid.UUID(PROJECT_ID),
            name="HIS 消息服务",
            profile_data={
                "schema_version": 2,
                "name": "HIS 消息服务",
                "modules": [{"name": "api", "knowledge_count": 2}],
                "health": {"score": 99},
                "llm_analysis": "legacy",
                "llm_status": "ok",
                "scan_meta": {"scanner": "repo_scan", "warnings": []},
            },
        )
        fake_session = AsyncMock()
        fake_session.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: project)

        async def _override_db():
            yield fake_session

        mock_knowledge.get_profile.return_value = self._knowledge_profile()
        mock_knowledge.stats.return_value = {
            "project_id": PROJECT_ID,
            "total": 5,
            "approved": 5,
            "by_freshness": {"active": 4, "stale": 1},
        }
        app.dependency_overrides[get_db_session] = _override_db
        try:
            resp = client.get(f"/api/v2/projects/{PROJECT_ID}/profile", headers=AUTH_HEADER)
        finally:
            app.dependency_overrides.pop(get_db_session, None)

        assert resp.status_code == 200
        body = resp.json()
        assert body["scan"]["schema_version"] == 2
        assert "health" not in body["scan"]
        assert "llm_analysis" not in body["scan"]
        assert "knowledge_count" not in body["scan"]["modules"][0]
        assert body["profile_data"] == body["scan"]
        assert body["knowledge_profile"]["properties"]["architecture"] == (
            "Django REST Framework 分层架构"
        )
        assert body["derived"]["health"]["total"] == 5
        assert body["derived"]["health"]["score"] == 80
        assert body["scan_meta"] == {"scanner": "repo_scan", "warnings": []}
        assert body["warnings"] == []
        assert "llm_analysis" not in body

    def test_get_profile_degrades_when_knowledge_unavailable(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        import uuid
        from types import SimpleNamespace

        from services.api.app import app, get_db_session

        project = SimpleNamespace(
            id=uuid.UUID(PROJECT_ID),
            name="HIS 消息服务",
            profile_data={"schema_version": 2, "scan_meta": {"warnings": []}},
        )
        fake_session = AsyncMock()
        fake_session.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: project)

        async def _override_db():
            yield fake_session

        mock_knowledge.get_profile.side_effect = RuntimeError("knowledge down")
        mock_knowledge.stats.side_effect = RuntimeError("knowledge down")
        mock_knowledge.list_nodes.side_effect = RuntimeError("knowledge down")
        app.dependency_overrides[get_db_session] = _override_db
        try:
            resp = client.get(f"/api/v2/projects/{PROJECT_ID}/profile", headers=AUTH_HEADER)
        finally:
            app.dependency_overrides.pop(get_db_session, None)

        assert resp.status_code == 200
        body = resp.json()
        assert body["knowledge_profile"] is None
        assert body["derived"]["health"] is None
        assert body["derived"]["module_knowledge_counts"] == {}
        assert body["warnings"]


class TestProjectRolesRoute:
    """前端能力门控数据源：真实项目角色由 API service 提供。"""

    def test_me_project_roles_returns_member_roles(self, client: TestClient):
        resp = client.get("/api/v2/me/project-roles", headers=AUTH_HEADER)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["is_admin"] is False
        assert body["project_roles"] == {pid: "pm" for pid in _TEST_PROJECT_IDS}
        assert body["project_scope"] == sorted(_TEST_PROJECT_IDS)

    def test_me_project_roles_marks_admin(self, admin_client: TestClient):
        resp = admin_client.get("/api/v2/me/project-roles", headers=AUTH_HEADER)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["is_admin"] is True
        assert body["project_roles"] is None
        assert body["project_scope"] is None


class TestCognitionRoutes:
    """T2.1 认知读模型与 Portfolio 路由。"""

    def test_internal_cognition_requires_internal_key(self, client: TestClient):
        resp = client.get(f"/internal/v2/projects/{PROJECT_ID}/cognition")
        assert resp.status_code == 401

    def test_internal_cognition_reuses_web_cognition_view(self, client: TestClient):
        with patch(
            "services.api.app.cognition_view.build_cognition_view",
            new=AsyncMock(return_value={"project_id": PROJECT_ID, "dimensions": []}),
        ) as mocked:
            resp = client.get(
                f"/internal/v2/projects/{PROJECT_ID}/cognition",
                headers={
                    "X-Internal-API-Key": "dev-internal-key",
                    "X-User-Id": "mcp-user-1",
                    "X-User-Role": "dev",
                    "X-User-Name": "%E7%AE%A1%E7%90%86%E5%91%98",
                },
            )
        assert resp.status_code == 200, resp.text
        mocked.assert_awaited_once()
        call_args = mocked.call_args.args
        assert call_args[2] == PROJECT_ID
        principal_user = call_args[1]
        assert principal_user["user_id"] == "mcp-user-1"
        assert principal_user["username"] == "管理员"
        assert principal_user["is_superuser"] is False
        assert principal_user["project_roles"] == {PROJECT_ID: "dev"}
        assert principal_user["project_scope"] == [PROJECT_ID]

    def test_get_project_cognition(self, client: TestClient):
        with patch(
            "services.api.app.cognition_view.build_cognition_view",
            new=AsyncMock(return_value={"project": {"id": PROJECT_ID}, "dimensions": []}),
        ) as mocked:
            resp = client.get(
                f"/api/v2/projects/{PROJECT_ID}/cognition", headers=AUTH_HEADER
            )
        assert resp.status_code == 200
        assert resp.json()["project"]["id"] == PROJECT_ID
        mocked.assert_awaited_once()

    def test_manage_only_routes_forbid_dev_and_viewer(self, client: TestClient):
        from services.api.app import app, get_current_user

        for role, expected_code in (("dev", 403), ("viewer", 403)):
            user = {
                **VALID_USER,
                "project_roles": {pid: role for pid in _TEST_PROJECT_IDS},
            }
            app.dependency_overrides[get_current_user] = lambda u=user: u
            try:
                for method, path in (
                    ("post", f"/api/v2/projects/{PROJECT_ID}/profile/scan"),
                    ("post", f"/api/v2/projects/{PROJECT_ID}/profile/rebuild"),
                    ("post", f"/api/v2/projects/{PROJECT_ID}/knowledge/rebuild"),
                    ("post", f"/api/v2/projects/{PROJECT_ID}/index"),
                    ("post", f"/api/v2/projects/{PROJECT_ID}/ingest"),
                    ("post", f"/api/v2/projects/{PROJECT_ID}/knowledge/k-001/verify"),
                ):
                    kwargs = {"json": {}} if path.endswith("/verify") else {}
                    resp = getattr(client, method)(path, headers=AUTH_HEADER, **kwargs)
                    assert resp.status_code == expected_code, (role, path, resp.status_code)
            finally:
                app.dependency_overrides[get_current_user] = lambda: VALID_USER

    def test_get_projects_portfolio(self, client: TestClient):
        payload = {
            "items": [{"id": PROJECT_ID, "cognition": {"status": "ready"}}],
            "total": 1,
            "summary": {"total": 1, "ready": 1},
        }
        with patch(
            "services.api.app.cognition_view.build_portfolio",
            new=AsyncMock(return_value=payload),
        ) as mocked:
            resp = client.get("/api/v2/projects/portfolio?limit=10", headers=AUTH_HEADER)
        assert resp.status_code == 200
        assert resp.json()["total"] == 1
        kwargs = mocked.call_args.kwargs
        assert kwargs["limit"] == 10 and kwargs["offset"] == 0


class TestIndexQueuesCognitionBuild:
    """兼容索引入口改为入队异步认知构建任务，不再同步等待 ingestion。"""

    def test_index_enqueues_build_task(
        self, mock_knowledge: AsyncMock, client: TestClient, tmp_path, monkeypatch
    ):
        import uuid
        from types import SimpleNamespace
        from unittest.mock import patch

        from services.api.app import app, get_db_session

        repo = tmp_path / "repo"
        repo.mkdir()
        monkeypatch.setenv("PROJECT_SOURCE_ROOTS", str(tmp_path))
        project = SimpleNamespace(
            id=uuid.UUID(PROJECT_ID),
            name="p",
            repo_path=str(repo),
            status="creating",
            indexed_at=None,
            indexed_revision=None,
            index_metadata=None,
            profile_data=None,
            source_type="local",
        )

        def _scalars_result(rows):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(rows)))

        fake_session = AsyncMock()
        fake_session.execute.side_effect = [
            SimpleNamespace(scalar_one_or_none=lambda: project),
            _scalars_result([]),
        ]
        fake_session.add = MagicMock()
        fake_session.commit = AsyncMock()

        async def _override_db():
            yield fake_session

        enqueue = AsyncMock(return_value={"task_id": "task-1", "status": "pending"})
        app.dependency_overrides[get_db_session] = _override_db
        with patch("services.api.app._enqueue_cognition_build_task", enqueue):
            try:
                resp = client.post(
                    f"/api/v2/projects/{PROJECT_ID}/index", headers=AUTH_HEADER
                )
            finally:
                app.dependency_overrides.pop(get_db_session, None)

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["queued"] is True
        assert body["task_id"] == "task-1"
        assert body["status"] == "indexing"
        assert body["errors"] == []
        enqueue.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_from_git_missing_binary_returns_clear_503(tmp_path):
    from fastapi import HTTPException

    import services.api.app as app_module

    with (
        patch.object(app_module, "_validate_remote_url", new=AsyncMock()),
        patch.object(
            app_module.subprocess, "run", side_effect=FileNotFoundError("git")
        ),
        pytest.raises(HTTPException) as exc,
    ):
        await app_module._create_from_git(
            tmp_path / "data",
            {"git_url": "https://example.com/repo.git"},
        )
    assert exc.value.status_code == 503
    assert "git" in str(exc.value.detail)


class TestDocumentIngestFreshness:
    """文档重新上传 freshness：稳定文档身份 + legacy raw_context 别名。"""

    def test_upload_reconcile_includes_stable_and_legacy_doc_ids(
        self, client: TestClient
    ):
        import uuid
        from types import SimpleNamespace
        from unittest.mock import patch

        from services.api import knowledge_proxy
        from services.api.app import app, get_db_session

        project = SimpleNamespace(id=uuid.UUID(PROJECT_ID), name="p")
        old_raw_id = uuid.uuid4()
        new_raw_id = str(uuid.uuid4())
        project_result = SimpleNamespace(scalar_one_or_none=lambda: project)
        raw_result = SimpleNamespace(
            scalars=lambda: SimpleNamespace(all=lambda: [old_raw_id])
        )
        fake_session = AsyncMock()
        fake_session.execute.side_effect = [project_result, raw_result]

        async def _override_db():
            yield fake_session

        fake_response = SimpleNamespace(
            status_code=200,
            text="ok",
            json=lambda: {
                "raw_context_id": new_raw_id,
                "items_count": 1,
                "embedding_ids": [],
                "content_hash": "hash-v2",
                "document_id": f"{PROJECT_ID}:req.md",
                "source_id": f"doc:{PROJECT_ID}:req.md",
            },
        )

        class _FakeAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def post(self, *args, **kwargs):
                return fake_response

        reconcile = AsyncMock(return_value={"degraded": False})
        app.dependency_overrides[get_db_session] = _override_db
        with (
            patch("services.api.app.httpx.AsyncClient", _FakeAsyncClient),
            patch.object(knowledge_proxy, "reconcile_source_freshness", reconcile),
        ):
            try:
                resp = client.post(
                    f"/api/v2/projects/{PROJECT_ID}/ingest",
                    headers=AUTH_HEADER,
                    files={"file": ("req.md", b"updated content", "text/markdown")},
                )
            finally:
                app.dependency_overrides.pop(get_db_session, None)

        assert resp.status_code == 200, resp.text
        reconcile.assert_awaited_once()
        source_revisions = reconcile.call_args.args[2]
        assert source_revisions[f"doc:{PROJECT_ID}:req.md"] == "hash-v2"
        assert source_revisions[f"doc:{new_raw_id}"] == "hash-v2"
        assert source_revisions[f"doc:{old_raw_id}"] == "hash-v2"

    def test_upload_rejects_oversized_document(self, client: TestClient, monkeypatch):
        import uuid
        from types import SimpleNamespace

        from services.api.app import app, get_db_session

        monkeypatch.setenv("DOCUMENT_UPLOAD_MAX_BYTES", "10")
        project = SimpleNamespace(id=uuid.UUID(PROJECT_ID), name="p")
        project_result = SimpleNamespace(scalar_one_or_none=lambda: project)
        fake_session = AsyncMock()
        fake_session.execute.return_value = project_result

        async def _override_db():
            yield fake_session

        app.dependency_overrides[get_db_session] = _override_db
        try:
            resp = client.post(
                f"/api/v2/projects/{PROJECT_ID}/ingest",
                headers=AUTH_HEADER,
                files={"file": ("big.md", b"x" * 11, "text/markdown")},
            )
        finally:
            app.dependency_overrides.pop(get_db_session, None)
        assert resp.status_code == 413


class TestKnowledgeNodeUpdateRoute:
    """T1.4 ModuleProfile 更新候选 API（权限/版本/冲突）。"""

    @staticmethod
    def _module_node(project_id: str = "11111111-1111-1111-1111-111111111111") -> dict:
        return {
            "node_id": "mod-1",
            "project_id": project_id,
            "type": "ModuleProfile",
            "title": "auth",
            "content": "认证模块",
            "properties": {
                "module_name": "auth",
                "responsibility": "认证模块",
                "module_kind": "business",
            },
            "tags": ["module"],
            "source": {"origin": "user"},
            "status": "approved",
            "freshness": "active",
            "confidence_score": 0.8,
            "version": 2,
            "created_at": "2026-06-01T10:00:00+00:00",
        }

    def test_pm_updates_module_profile_success(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        mock_knowledge.get_node.return_value = self._module_node()
        mock_knowledge.list_nodes.return_value = {"items": []}
        body = {
            "base_version": 2,
            "operation_id": "op-mod-1",
            "properties": {
                "module_name": "auth",
                "responsibility": "认证与授权",
                "module_kind": "business",
                "related_requirements": ["REQ-001"],
            },
        }
        resp = client.put(
            f"/api/v2/projects/{PROJECT_ID}/knowledge/nodes/mod-1",
            json=body,
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["batch_id"] == "b-001"
        args = mock_knowledge.submit.call_args
        assert args.kwargs["batch_type"] == "update_node"
        assert args.kwargs["items"][0]["action"] == "update"
        params = mock_knowledge.list_nodes.call_args.kwargs["params"]
        assert params["module_name"] == "auth"
        assert params["module_kind"] == "code_directory"

    def test_dev_can_submit_candidate_and_viewer_forbidden(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        from services.api.app import app, get_current_user

        mock_knowledge.get_node.return_value = self._module_node()
        mock_knowledge.list_nodes.return_value = {"items": []}
        dev_user = {
            **VALID_USER,
            "project_roles": {pid: "dev" for pid in _TEST_PROJECT_IDS},
        }
        app.dependency_overrides[get_current_user] = lambda: dev_user
        try:
            dev_resp = client.put(
                f"/api/v2/projects/{PROJECT_ID}/knowledge/nodes/mod-1",
                json={"base_version": 2, "title": "auth"},
                headers=AUTH_HEADER,
            )
        finally:
            app.dependency_overrides[get_current_user] = lambda: VALID_USER
        assert dev_resp.status_code == 200, dev_resp.text
        assert mock_knowledge.submit.await_count == 1

        viewer = {
            **VALID_USER,
            "project_roles": {pid: "viewer" for pid in _TEST_PROJECT_IDS},
        }
        app.dependency_overrides[get_current_user] = lambda: viewer
        try:
            viewer_resp = client.put(
                f"/api/v2/projects/{PROJECT_ID}/knowledge/nodes/mod-1",
                json={"base_version": 2, "title": "nope"},
                headers=AUTH_HEADER,
            )
        finally:
            app.dependency_overrides[get_current_user] = lambda: VALID_USER
        assert viewer_resp.status_code == 403

    def test_revalidate_returns_diff_hint_without_writing(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        import uuid
        from types import SimpleNamespace

        from services.api.app import app, get_db_session

        project = SimpleNamespace(
            id=uuid.UUID(PROJECT_ID),
            indexed_revision="rev-new",
            profile_data=None,
        )
        fake_session = AsyncMock()
        fake_session.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: project)
        node = self._module_node()
        node["source"] = {
            "code_refs": [
                {
                    "source_id": f"repo:{PROJECT_ID}",
                    "repo_revision": "rev-old",
                    "file_path": "src/auth",
                    "symbol_kind": "directory",
                }
            ]
        }
        mock_knowledge.get_node.return_value = node

        async def _override_db():
            yield fake_session

        app.dependency_overrides[get_db_session] = _override_db
        try:
            resp = client.post(
                f"/api/v2/projects/{PROJECT_ID}/knowledge/nodes/mod-1/revalidate",
                headers=AUTH_HEADER,
            )
        finally:
            app.dependency_overrides.pop(get_db_session, None)

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["stale"] is True
        assert body["diffs"][0]["recorded_revision"] == "rev-old"
        assert body["diffs"][0]["current_revision"] == "rev-new"
        mock_knowledge.submit.assert_not_awaited()
        mock_knowledge.update_node.assert_not_awaited()

    def test_stale_base_version_returns_409(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        mock_knowledge.get_node.return_value = self._module_node()
        resp = client.put(
            f"/api/v2/projects/{PROJECT_ID}/knowledge/nodes/mod-1",
            json={"base_version": 1, "title": "stale"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"]["code"] == "VERSION_CONFLICT"


class TestKnowledgeRevisionRoutes:
    """T0.4 知识版本历史 BFF 代理路由。"""

    def test_list_and_get_node_revisions(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        base = f"/api/v2/projects/{PROJECT_ID}/knowledge/nodes/k-001"
        resp = client.get(f"{base}/revisions?limit=10&offset=0", headers=AUTH_HEADER)
        assert resp.status_code == 200
        assert resp.json()["total"] == 2
        mock_knowledge.list_node_revisions.assert_awaited_once()
        assert mock_knowledge.list_node_revisions.call_args.kwargs == {
            "limit": 10,
            "offset": 0,
        }

        resp2 = client.get(f"{base}/revisions/1", headers=AUTH_HEADER)
        assert resp2.status_code == 200
        assert resp2.json()["version"] == 1
        mock_knowledge.get_node_revision.assert_awaited_once()

    def test_restore_revision_requires_manage(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        from services.api.app import app, get_current_user

        base = f"/api/v2/projects/{PROJECT_ID}/knowledge/nodes/k-001/restore"
        resp = client.post(
            base,
            json={"version": 1, "operation_id": "op-r1"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        assert resp.json()["version"] == 3
        mock_knowledge.restore_node_revision.assert_awaited_once()

        viewer = {
            **VALID_USER,
            "project_roles": {pid: "viewer" for pid in _TEST_PROJECT_IDS},
        }
        app.dependency_overrides[get_current_user] = lambda: viewer
        try:
            forbidden = client.post(
                base,
                json={"version": 1, "operation_id": "op-r2"},
                headers=AUTH_HEADER,
            )
        finally:
            app.dependency_overrides[get_current_user] = lambda: VALID_USER
        assert forbidden.status_code == 403

    def test_revision_node_project_mismatch_returns_404(
        self, mock_knowledge: AsyncMock, client: TestClient
    ):
        mock_knowledge.get_node.return_value = {
            "node_id": "k-foreign",
            "project_id": "22222222-2222-2222-2222-222222222222",
            "type": "Glossary",
            "title": "other",
            "content": "",
            "properties": {},
            "tags": [],
            "source": {},
            "status": "approved",
            "freshness": "active",
            "confidence_score": 0.8,
            "version": 1,
            "created_at": "",
        }
        resp = client.get(
            f"/api/v2/projects/{PROJECT_ID}/knowledge/nodes/k-foreign/revisions",
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 404
        mock_knowledge.list_node_revisions.assert_not_awaited()
