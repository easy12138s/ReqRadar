"""BFF knowledge_proxy 单元测试（mock knowledge-service client）。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from services.api import knowledge_proxy
from services.api.knowledge_proxy import (
    build_release_sync_payload,
    canonical_type,
    legacy_type,
    node_to_entry,
    search_item_to_entry,
    submit_profile_rebuild,
    user_principal,
)

USER = {
    "user_id": str(uuid.uuid4()),
    "username": "alice",
    "role": "user",
    "is_superuser": False,
}


@pytest.fixture()
def mock_k(monkeypatch):
    k = AsyncMock()
    monkeypatch.setattr(knowledge_proxy, "knowledge_client", k)
    return k


def test_type_mapping_and_principals():
    assert legacy_type("Glossary") == "glossary"
    assert legacy_type("ModuleProfile") == "module_profile"
    assert canonical_type("module_profile") == "ModuleProfile"
    assert canonical_type("architecture_constraint") == "Constraint"
    pid = str(uuid.uuid4())
    p = user_principal(USER, project_id=pid)
    assert p.role == "pm"
    assert p.project_scope == frozenset({uuid.UUID(pid)})
    admin = user_principal({"user_id": "a", "role": "admin"}, project_scope=[pid])
    assert admin.role == "admin"
    assert admin.project_scope == frozenset({uuid.UUID(pid)})
    with pytest.raises(HTTPException) as exc:
        user_principal(USER, project_id="not-a-uuid")
    assert exc.value.status_code == 400


def test_node_to_entry_both_canonical_and_legacy_fields():
    node = {
        "node_id": "n1",
        "project_id": "p1",
        "type": "Risk",
        "title": "令牌泄露风险",
        "content": "风险描述",
        "properties": {"risk_description": "x", "severity": "high"},
        "tags": ["risk"],
        "source": {"origin": "analysis", "evidence_id": "ev-1"},
        "status": "approved",
        "freshness": "active",
        "confidence_score": 0.8,
        "version": 2,
        "created_at": "2026-12-01T00:00:00+00:00",
        "vector_ready": True,
    }
    entry = node_to_entry(node, project_id="p1")
    assert entry["knowledge_id"] == "n1"
    assert entry["knowledge_type"] == "Risk"
    assert entry["legacy_knowledge_type"] == "risk"
    assert entry["topic"] == "令牌泄露风险"
    assert entry["confidence"] == 0.8
    assert entry["evidence_ids"] == ["ev-1"]
    assert entry["vector_ready"] is True


def test_search_item_entry_preserves_rank_fields():
    item = {
        "node_id": "n1",
        "node_type": "Glossary",
        "title": "令牌",
        "content": "认证凭证",
        "score": 0.9,
        "rank_score": 0.03,
        "rank_score_kind": "rrf",
        "score_kind": "vector",
        "vector_ready": True,
        "confidence_score": 0.7,
    }
    entry = search_item_to_entry(item, project_id="p1")
    assert entry["knowledge_type"] == "Glossary"
    assert entry["rank_score"] == 0.03
    assert entry["rank_score_kind"] == "rrf"
    assert entry["score_kind"] == "vector"
    assert entry["confidence"] == 0.7


@pytest.mark.asyncio
async def test_list_and_search_pass_canonical_filters(mock_k):
    pid = str(uuid.uuid4())
    mock_k.list_nodes.return_value = {
        "items": [
            {
                "node_id": "n1",
                "project_id": pid,
                "type": "Glossary",
                "title": "令牌",
                "content": "定义",
                "properties": {},
                "tags": [],
                "source": {},
                "status": "approved",
                "freshness": "active",
                "confidence_score": 0.8,
                "version": 1,
                "created_at": "",
            }
        ],
        "total": 1,
    }
    out = await knowledge_proxy.list_project_knowledge(
        USER, pid, freshness="active", min_confidence=0.5, knowledge_types="glossary,risk"
    )
    assert out["summaries"] == {"Glossary": 1}
    params = mock_k.list_nodes.call_args.kwargs["params"]
    assert params["node_types"] == ["Glossary", "Risk"]
    assert params["freshness"] == "active"
    assert params["confidence_min"] == 0.5

    mock_k.search.return_value = {
        "fused": [
            {
                "node_id": "n1",
                "node_type": "Glossary",
                "title": "令牌",
                "content": "定义",
                "score": 0.9,
                "rank_score": 0.03,
                "rank_score_kind": "rrf",
                "score_kind": "vector",
                "vector_ready": True,
            }
        ],
        "degraded": False,
        "query_terms": ["令牌"],
        "candidates_total": 1,
    }
    out2 = await knowledge_proxy.search_project_knowledge(
        USER, pid, {"query": "令牌", "knowledge_types": ["glossary"], "top_k": 5}
    )
    assert out2["total"] == 1 and out2["items"][0]["rank_score_kind"] == "rrf"
    assert mock_k.search.call_args.kwargs["node_types"] == ["Glossary"]


@pytest.mark.asyncio
async def test_submit_profile_rebuild_builds_candidate_batch(mock_k):
    pid = str(uuid.uuid4())
    mock_k.submit.return_value = {
        "batch_id": "b-1",
        "status": "pending_review",
        "decision": None,
        "created": [],
    }
    profile = {
        "description": "项目描述",
        "tech_stack": {"backend": ["python"], "database": ["postgres"]},
        "architecture_style": "微服务",
        "modules": [{"name": "auth", "description": "鉴权", "code_path": "src/auth"}],
        "constraints": [{"text": "必须走统一鉴权"}],
    }
    res = await submit_profile_rebuild(USER, pid, project_name="ReqRadar", profile=profile)
    assert res["status"] == "pending_review"
    assert res["pending"] == 3
    args = mock_k.submit.call_args
    items = args.kwargs["items"]
    assert {i["entity_type"] for i in items} == {"ProjectProfile", "ModuleProfile", "Constraint"}
    assert args.kwargs["batch_type"] == "submit_knowledge"
    assert "profile-rebuild:" in args.kwargs["operation_id"]


def test_build_release_sync_payload_uses_release_external_id():
    pid = uuid.uuid4()
    release = SimpleNamespace(
        id=42,
        project_id=pid,
        release_code="REL-001",
        version=3,
        title="需求发布",
        content="需求正文",
    )
    payload = build_release_sync_payload(release, USER)
    assert payload["batch_type"] == "sync_requirement"
    item = payload["items"][0]
    assert item["entity_type"] == "Requirement"
    props = item["payload"]["properties"]
    assert props["external_id"] == "42"
    assert props["version"] == "3"
    assert item["payload"]["source"]["release_id"] == "42"
    assert item["payload"]["source"]["origin"] == "import"
    assert payload["requirement_sync"]["external_id"] == "42"
    assert payload["requirement_sync"]["requirement_key"] == "REL-001:v3"
    assert payload["requirement_sync"]["source_ref"] == "reqradar://releases/42"
    assert payload["items"][0]["payload"]["requirement_key"] == "REL-001:v3"
    assert payload["requirement_sync"].get("supersedes_external_id") is None

    payload_v2 = build_release_sync_payload(release, USER, supersedes_external_id="41")
    assert payload_v2["requirement_sync"]["supersedes_external_id"] == "41"
    assert payload_v2["items"][0]["payload"]["properties"]["supersedes_external_id"] == "41"


@pytest.mark.asyncio
async def test_graph_wrappers_add_compat_fields(mock_k):
    pid = str(uuid.uuid4())
    mock_k.graph_neighbors.return_value = {
        "project_id": pid,
        "node_id": "n1",
        "items": [
            {
                "node_id": "n2",
                "title": "邻居",
                "type": "Risk",
                "edge_types": ["impacts"],
                "depth": 1,
            }
        ],
    }
    out = await knowledge_proxy.graph_neighbors(USER, pid, node_id="n1")
    assert out["total"] == 1
    assert out["neighbors"][0]["type"] == "risk"
    mock_k.graph_path.return_value = {"paths": [{"length": 1}], "total": 1}
    path = await knowledge_proxy.graph_path(USER, pid, from_id="a", to_id="b")
    assert path["found"] is True
    mock_k.graph_subgraph.return_value = {"nodes": [{}], "edges": []}
    sub = await knowledge_proxy.graph_subgraph(USER, pid, node_id="a")
    assert sub["total_nodes"] == 1 and sub["total_edges"] == 0
