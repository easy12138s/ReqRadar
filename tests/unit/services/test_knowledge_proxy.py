"""BFF knowledge_proxy 单元测试（mock knowledge-service client）。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from services.api import knowledge_proxy
from services.api.actor_names import attach_actor_names
from services.api.knowledge_proxy import (
    build_release_sync_payload,
    canonical_type,
    legacy_type,
    node_to_entry,
    search_item_to_entry,
    submit_node_update,
    submit_profile_rebuild,
    user_principal,
)

USER = {
    "user_id": str(uuid.uuid4()),
    "username": "alice",
    "role": "user",
    "is_superuser": False,
}


def _scoped_user(pid: str) -> dict:
    return {
        **USER,
        "project_scope": [pid],
        "project_roles": {pid: "pm"},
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
    p = user_principal(_scoped_user(pid), project_id=pid)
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
        "quality": {
            "human_verified": True,
            "verification_count": 1,
            "last_verified_at": "2026-12-02T00:00:00+00:00",
            "last_verified_by": "pm-1",
        },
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
    assert entry["quality"]["human_verified"] is True
    assert entry["quality"]["last_verified_by"] == "pm-1"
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
        "score_kind": "exact",
        "requirement_key": "SYS-1795",
        "source_doc": "requirements/v2.19.md#1",
        "vector_ready": True,
        "confidence_score": 0.7,
    }
    entry = search_item_to_entry(item, project_id="p1")
    assert entry["knowledge_type"] == "Glossary"
    assert entry["rank_score"] == 0.03
    assert entry["rank_score_kind"] == "rrf"
    assert entry["score_kind"] == "exact"
    assert entry["requirement_key"] == "SYS-1795"
    assert entry["source_doc"] == "requirements/v2.19.md#1"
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
        _scoped_user(pid),
        pid,
        freshness="active",
        min_confidence=0.5,
        knowledge_types="glossary,risk",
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
        _scoped_user(pid),
        pid,
        {"query": "令牌", "knowledge_types": ["glossary"], "top_k": 5, "min_score": 0.8},
    )
    assert out2["total"] == 1 and out2["items"][0]["rank_score_kind"] == "rrf"
    assert mock_k.search.call_args.kwargs["node_types"] == ["Glossary"]
    assert mock_k.search.call_args.kwargs["min_score"] == 0.8


@pytest.mark.asyncio
async def test_search_global_knowledge_aggregates_accessible_projects(mock_k):
    p1 = str(uuid.uuid4())
    p2 = str(uuid.uuid4())
    user = {
        **USER,
        "project_scope": [p1, p2],
        "project_roles": {p1: "pm", p2: "dev"},
    }

    async def fake_search(principal, project_id, query, **kwargs):
        return {
            "fused": [
                {
                    "node_id": f"n-{project_id[:4]}",
                    "node_type": "Requirement",
                    "title": f"{project_id} 登录需求",
                    "content": "OAuth 登录",
                    "score": 0.5 if project_id == p1 else 0.8,
                    "rank_score": 0.1 if project_id == p1 else 0.9,
                    "confidence_score": 0.9,
                }
            ],
            "degraded": False,
        }

    mock_k.search.side_effect = fake_search
    out = await knowledge_proxy.search_global_knowledge(
        user,
        "登录",
        [p1, p2],
        top_k_per_project=3,
        project_names={p1: "项目一", p2: "项目二"},
    )
    assert out["projects_searched"] == 2
    assert out["total"] == 2
    assert out["items"][0]["project_id"] == p2
    assert out["items"][0]["project_name"] == "项目二"
    assert mock_k.search.await_count == 2
    assert all(call.kwargs.get("skip_rerank") is True for call in mock_k.search.await_args_list)
    assert out["degraded"] is False
    assert out["total"] == 2


@pytest.mark.asyncio
async def test_search_global_knowledge_keeps_failures_degraded_and_env_rollback(mock_k, monkeypatch):
    p1 = str(uuid.uuid4())
    p2 = str(uuid.uuid4())
    user = {**USER, "project_scope": [p1, p2], "project_roles": {p1: "pm", p2: "pm"}}
    calls = []

    async def fake_search(principal, project_id, query, **kwargs):
        calls.append(kwargs)
        if project_id == p1:
            return {"fused": [], "degraded": False}
        raise RuntimeError("timeout")

    mock_k.search.side_effect = fake_search
    monkeypatch.setenv("GLOBAL_SEARCH_SKIP_RERANK", "0")
    out = await knowledge_proxy.search_global_knowledge(user, "登录", [p1, p2], top_k_per_project=3)
    assert out["projects_searched"] == 1
    assert out["degraded"] is True
    assert out["degraded_reason"] == "1 个项目检索失败或降级"
    assert all(call.get("skip_rerank") is False for call in calls)


@pytest.mark.asyncio
async def test_submit_profile_rebuild_builds_candidate_batch(mock_k):
    pid = str(uuid.uuid4())
    mock_k.get_profile.return_value = {"profile": None}
    mock_k.list_nodes.return_value = {"items": []}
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
        "scan_meta": {"scanner_version": "repo_scan@2", "source_revision": "sha-1"},
        "modules": [{"name": "auth", "description": "鉴权", "code_path": "src/auth"}],
        "constraints": [{"text": "必须走统一鉴权"}],
    }
    res = await submit_profile_rebuild(
        _scoped_user(pid), pid, project_name="ReqRadar", profile=profile
    )
    assert res["status"] == "pending_review"
    assert res["pending"] == 2
    assert res["module_candidates"] == 1
    args = mock_k.submit.call_args
    items = args.kwargs["items"]
    assert len(items) == 2
    item = items[0]
    assert item["entity_type"] == "ProjectProfile"
    assert item["action"] == "create"
    assert item["payload"]["source"] == {
        "source_ref": "profile:rebuild",
        "generated_by": "repo_scan@2",
        "repo_revision": "sha-1",
    }
    assert item["payload"]["properties"]["tech_stack"] == ["python", "postgres"]
    module_item = items[1]
    assert module_item["entity_type"] == "ModuleProfile"
    assert module_item["action"] == "create"
    assert module_item["payload"]["properties"]["module_kind"] == "code_directory"
    assert module_item["payload"]["properties"]["paths"] == ["src/auth"]
    assert module_item["payload"]["source"]["code_refs"] == [
        {
            "source_id": f"repo:{pid}",
            "repo_revision": "sha-1",
            "file_path": "src/auth",
            "symbol_kind": "directory",
        }
    ]
    assert args.kwargs["batch_type"] == "profile_rebuild"
    assert "profile-rebuild:" in args.kwargs["operation_id"]


@pytest.mark.asyncio
async def test_submit_profile_rebuild_updates_existing_with_base_version(mock_k):
    pid = str(uuid.uuid4())
    mock_k.get_profile.return_value = {
        "profile": {
            "node_id": "node-1",
            "version": 3,
            "title": "旧标题",
            "content": "旧描述",
            "properties": {"name": "ReqRadar"},
        }
    }
    mock_k.submit.return_value = {
        "batch_id": "b-2",
        "status": "pending_review",
        "decision": None,
        "created": [],
    }
    profile = {
        "description": "新描述",
        "tech_stack": {"backend": ["python"]},
        "architecture_style": "微服务",
    }

    res = await submit_profile_rebuild(
        _scoped_user(pid), pid, project_name="ReqRadar", profile=profile
    )
    assert res["batch_id"] == "b-2"
    args = mock_k.submit.call_args
    items = args.kwargs["items"]
    assert len(items) == 1
    payload = items[0]["payload"]
    assert items[0]["action"] == "update"
    assert items[0]["entity_type"] == "ProjectProfile"
    assert payload["node_id"] == "node-1"
    assert payload["base_version"] == 3
    assert args.kwargs["batch_type"] == "profile_rebuild"
    op1 = args.kwargs["operation_id"]

    # 内容不变重试：operation_id 稳定（含 base_version）
    await submit_profile_rebuild(
        _scoped_user(pid), pid, project_name="ReqRadar", profile=profile
    )
    assert mock_k.submit.call_args.kwargs["operation_id"] == op1


@pytest.mark.asyncio
async def test_submit_profile_rebuild_noop_when_content_unchanged(mock_k):
    pid = str(uuid.uuid4())
    profile = {
        "description": "项目描述",
        "tech_stack": ["python"],
        "architecture_style": "微服务",
    }
    mock_k.get_profile.return_value = {
        "profile": {
            "node_id": "node-1",
            "version": 4,
            "title": "项目知识画像: ReqRadar",
            "content": "项目描述",
            "properties": {
                "name": "ReqRadar",
                "description": "项目描述",
                "tech_stack": ["python"],
                "architecture": "微服务",
            },
        }
    }
    res = await submit_profile_rebuild(
        _scoped_user(pid), pid, project_name="ReqRadar", profile=profile
    )
    assert res["status"] == "noop"
    assert res["total"] == 0
    mock_k.submit.assert_not_awaited()


@pytest.mark.asyncio
async def test_submit_node_update_builds_update_item_and_preserves_source(mock_k):
    pid = str(uuid.uuid4())
    mock_k.get_node.return_value = {
        "node_id": "mod-1",
        "project_id": pid,
        "type": "ModuleProfile",
        "version": 2,
        "title": "auth",
        "content": "认证",
        "properties": {"module_name": "auth", "responsibility": "认证", "module_kind": "business"},
        "tags": ["module"],
        "source": {
            "origin": "user",
            "code_refs": [
                {"source_id": f"repo:{pid}", "file_path": "src/auth", "symbol_kind": "directory"}
            ],
        },
    }
    mock_k.list_nodes.return_value = {"items": []}
    mock_k.submit.return_value = {
        "batch_id": "b-upd",
        "status": "pending_review",
        "decision": None,
        "items": [],
    }
    patch = {
        "base_version": 2,
        "properties": {
            "module_name": "auth",
            "responsibility": "认证与授权",
            "module_kind": "business",
            "related_requirements": ["REQ-001"],
        },
        "tags": ["module", "business"],
    }
    res = await submit_node_update(_scoped_user(pid), pid, "mod-1", patch, "op-upd-1")
    assert res["batch_id"] == "b-upd"
    args = mock_k.submit.call_args
    assert args.kwargs["batch_type"] == "update_node"
    assert args.kwargs["operation_id"] == "op-upd-1"
    item = args.kwargs["items"][0]
    assert item["action"] == "update"
    assert item["entity_type"] == "ModuleProfile"
    payload = item["payload"]
    assert payload["node_id"] == "mod-1"
    assert payload["base_version"] == 2
    assert payload["properties"]["related_requirements"] == ["REQ-001"]
    # 未传 source 时保留节点原有 source（含 code_refs）
    assert payload["source"]["code_refs"][0]["file_path"] == "src/auth"


@pytest.mark.asyncio
async def test_submit_node_update_rejects_stale_base_version_and_kind_conflict(mock_k):
    pid = str(uuid.uuid4())
    mock_k.get_node.return_value = {
        "node_id": "mod-1",
        "project_id": pid,
        "type": "ModuleProfile",
        "version": 3,
        "properties": {"module_name": "auth", "responsibility": "认证", "module_kind": "business"},
        "source": {},
    }
    with pytest.raises(HTTPException) as exc:
        await submit_node_update(_scoped_user(pid), pid, "mod-1", {"base_version": 2})
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "VERSION_CONFLICT"
    mock_k.submit.assert_not_awaited()

    mock_k.list_nodes.return_value = {
        "items": [
            {
                "node_id": "dir-1",
                "type": "ModuleProfile",
                "properties": {
                    "module_name": "auth",
                    "responsibility": "目录",
                    "module_kind": "code_directory",
                },
            }
        ]
    }
    with pytest.raises(HTTPException) as exc2:
        await submit_node_update(
            _scoped_user(pid),
            pid,
            "mod-1",
            {
                "base_version": 3,
                "properties": {
                    "module_name": "auth",
                    "responsibility": "认证",
                    "module_kind": "business",
                },
            },
        )
    assert exc2.value.status_code == 409
    assert exc2.value.detail["error"]["code"] == "MODULE_KIND_CONFLICT"
    mock_k.submit.assert_not_awaited()


def test_build_release_sync_payload_uses_release_external_id():
    pid = uuid.uuid4()
    release = SimpleNamespace(
        id=42,
        project_id=pid,
        release_code="REL-001",
        version=3,
        title="需求发布",
        content="需求正文",
        context_json={"requirement_document_id": str(uuid.uuid4())},
    )
    payload = build_release_sync_payload(release, USER)
    assert payload["batch_type"] == "sync_requirement"
    item = payload["items"][0]
    assert item["entity_type"] == "Requirement"
    props = item["payload"]["properties"]
    assert props["external_id"] == "42"
    assert props["version"] == "3"
    assert props["source_document_id"] == release.context_json["requirement_document_id"]
    assert item["payload"]["source"]["release_id"] == "42"
    assert item["payload"]["source"]["origin"] == "import"
    assert item["payload"]["source"]["document_id"] == "REL-001"
    assert payload["requirement_sync"]["document_id"] == "REL-001"
    assert payload["requirement_sync"]["external_id"] == "42"
    assert payload["requirement_sync"]["source_document_id"] == release.context_json["requirement_document_id"]
    assert payload["requirement_sync"]["requirement_key"] == "REL-001:v3"
    assert payload["requirement_sync"]["source_ref"] == "reqradar://releases/42"
    assert payload["items"][0]["payload"]["requirement_key"] == "REL-001:v3"
    assert payload["requirement_sync"].get("supersedes_external_id") is None

    payload_v2 = build_release_sync_payload(release, USER, supersedes_external_id="41")
    assert payload_v2["requirement_sync"]["supersedes_external_id"] == "41"
    assert payload_v2["items"][0]["payload"]["properties"]["supersedes_external_id"] == "41"

    # release_code 缺失时 document_id 仍需非空回退
    release_no_code = SimpleNamespace(
        id=43,
        project_id=pid,
        release_code="",
        version=1,
        title="无编码需求",
        content="正文",
    )
    payload_fallback = build_release_sync_payload(release_no_code, USER)
    fallback_doc = payload_fallback["items"][0]["payload"]["source"]["document_id"]
    assert fallback_doc
    assert payload_fallback["requirement_sync"]["document_id"] == fallback_doc
    assert payload_fallback["requirement_sync"]["requirement_key"] == "release:43:v1"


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
    out = await knowledge_proxy.graph_neighbors(_scoped_user(pid), pid, node_id="n1")
    assert out["total"] == 1
    assert out["neighbors"][0]["type"] == "risk"
    mock_k.graph_path.return_value = {"paths": [{"length": 1}], "total": 1}
    path = await knowledge_proxy.graph_path(_scoped_user(pid), pid, from_id="a", to_id="b")
    assert path["found"] is True
    mock_k.graph_subgraph.return_value = {"nodes": [{}], "edges": []}
    sub = await knowledge_proxy.graph_subgraph(_scoped_user(pid), pid, node_id="a")
    assert sub["total_nodes"] == 1 and sub["total_edges"] == 0


@pytest.mark.asyncio
async def test_graph_overview_tree_overview_and_reindex_wrappers(mock_k):
    pid = str(uuid.uuid4())
    mock_k.get_overview.return_value = {"project_id": pid, "nodes": {"total": 1}}
    ov = await knowledge_proxy.get_project_overview(_scoped_user(pid), pid)
    assert ov["nodes"]["total"] == 1
    assert mock_k.get_overview.call_args.args[1] == pid

    mock_k.graph_overview.return_value = {
        "nodes": [
            {
                "node_id": "n1",
                "type": "Requirement",
                "title": "需求",
                "content_preview": "预览",
                "status": "approved",
                "freshness": "active",
                "confidence_score": 0.8,
                "vector_ready": True,
            }
        ],
        "edges": [{"source": "n1", "target": "n2", "edge_type": "implements"}],
        "total": 1,
        "limit": 100,
        "offset": 0,
        "has_more": False,
    }
    graph = await knowledge_proxy.graph_overview(
        _scoped_user(pid), pid, node_types="requirement,constraint", q="需求", limit=100
    )
    assert graph["nodes"][0]["knowledge_type"] == "Requirement"
    assert graph["nodes"][0]["content_preview"] == "预览"
    assert graph["edge_count"] == 1
    kwargs = mock_k.graph_overview.call_args.kwargs
    assert kwargs["node_types"] == ["Requirement", "Constraint"]

    mock_k.graph_explorer.return_value = {
        "nodes": [
            {
                "node_id": "n1",
                "type": "Requirement",
                "title": "需求",
                "content_preview": "预览",
                "status": "approved",
                "freshness": "active",
                "confidence_score": 0.8,
                "vector_ready": True,
            }
        ],
        "edges": [{"source": "n1", "target": "n2", "edge_type": "relates_to"}],
        "total": 120,
        "returned": 1,
        "limit": 5000,
        "max_nodes": 5000,
        "truncated": True,
    }
    explorer = await knowledge_proxy.graph_explorer(
        _scoped_user(pid), pid, status="all", limit=99999
    )
    assert explorer["nodes"][0]["knowledge_type"] == "Requirement"
    assert explorer["truncated"] is True
    assert explorer["node_count"] == 1 and explorer["edge_count"] == 1
    assert mock_k.graph_explorer.call_args.kwargs["limit"] == 5000
    assert mock_k.graph_explorer.call_args.kwargs["status"] == "all"

    mock_k.graph_tree.return_value = {
        "requirements": [{"node_id": "r1", "type": "Requirement", "title": "需求"}],
        "assets": [{"node_id": "a1", "type": "Risk", "title": "风险"}],
        "links": [{"source": "r1", "target": "a1", "edge_type": "relates_to"}],
        "total": 1,
        "limit": 100,
        "offset": 0,
        "has_more": False,
    }
    tree = await knowledge_proxy.graph_tree(_scoped_user(pid), pid, q="需求")
    assert tree["requirements"][0]["knowledge_type"] == "Requirement"
    assert tree["assets"][0]["knowledge_type"] == "Risk"
    assert tree["links"][0]["edge_type"] == "relates_to"

    mock_k.list_reindex.return_value = {"items": [], "limit": 50, "offset": 0}
    tasks = await knowledge_proxy.list_reindex_tasks(_scoped_user(pid), pid)
    assert tasks["items"] == []
    assert mock_k.list_reindex.call_args.kwargs["params"]["project_id"] == pid

    mock_k.create_reindex.return_value = {"task_id": "t1", "project_id": pid}
    created = await knowledge_proxy.create_reindex_task(
        _scoped_user(pid), pid, {"node_ids": ["n1"], "batch_size": 10}
    )
    assert created["task_id"] == "t1"
    assert mock_k.create_reindex.call_args.kwargs["node_ids"] == ["n1"]
    with pytest.raises(HTTPException) as exc:
        await knowledge_proxy.create_reindex_task(_scoped_user(pid), pid, {"node_ids": "bad"})
    assert exc.value.status_code == 400


def test_requirement_sync_payload_matches_schema():
    from services.knowledge.schemas import RequirementSyncRequest

    release = SimpleNamespace(
        id=99,
        project_id=uuid.uuid4(),
        release_code="REL-009",
        version=2,
        title="需求发布",
        content="需求正文",
        context_json={
            "doc_ref": {
                "raw_context_id": "rc-99",
                "content_hash": "hash-99",
                "document_id": "doc-99",
                "source_id": "doc:source-99",
            },
            "doc_refs": [{"raw_context_id": "rc-100", "content_hash": "hash-100"}],
            "evidence": [{"evidence_id": "ev-1", "kind": "requirement_doc"}],
        },
    )
    payload = build_release_sync_payload(release, USER)
    request_body = {
        **payload["requirement_sync"],
        "project_id": str(release.project_id),
        "operation_id": "req-sync:release:99:v2",
    }
    parsed = RequirementSyncRequest.model_validate(request_body)
    assert parsed.source_ref == "reqradar://releases/99"
    assert parsed.requirement_key == "REL-009:v2"
    assert parsed.doc_ref is not None
    assert parsed.doc_ref["raw_context_id"] == "rc-99"
    assert parsed.doc_refs == [{"raw_context_id": "rc-100", "content_hash": "hash-100"}]
    assert parsed.evidence == [{"evidence_id": "ev-1", "kind": "requirement_doc"}]
    item_source = payload["items"][0]["payload"]["source"]
    assert item_source["doc_refs"] == parsed.doc_refs
    assert item_source["evidence"] == parsed.evidence


def test_principal_lax_mode_and_unowned_denied():
    pid = str(uuid.uuid4())
    pm = user_principal(_scoped_user(pid), project_id=pid)
    assert pm.role == "pm"
    assert pm.lax_mode is True
    dev_user = {
        **USER,
        "project_scope": [pid],
        "project_roles": {pid: "dev"},
    }
    dev = user_principal(dev_user, project_id=pid)
    assert dev.role == "dev"
    assert dev.lax_mode is False
    with pytest.raises(HTTPException) as exc:
        user_principal(USER, project_id=pid)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_list_pagination_and_search_freshness_fields(mock_k):
    pid = str(uuid.uuid4())
    mock_k.list_nodes.return_value = {
        "items": [
            {
                "node_id": "n1",
                "project_id": pid,
                "type": "Glossary",
                "title": "分页术语",
                "content": "内容",
                "properties": {},
                "tags": [],
                "source": {},
                "status": "approved",
                "freshness": "stale",
                "confidence_score": 0.8,
                "version": 1,
                "created_at": "2026-12-01T00:00:00+00:00",
            }
        ],
        "total": 120,
        "has_more": True,
    }
    mock_k.stats.return_value = {
        "project_id": pid,
        "total": 120,
        "approved": 120,
        "by_type": {"Glossary": 120},
        "by_freshness": {"active": 100, "stale": 20},
    }
    out = await knowledge_proxy.list_project_knowledge(_scoped_user(pid), pid, limit=10, offset=20)
    params = mock_k.list_nodes.call_args.kwargs["params"]
    assert params["limit"] == 10
    assert params["offset"] == 20
    assert out["limit"] == 10 and out["offset"] == 20
    assert out["total"] == 120
    assert out["has_more"] is True
    assert out["summaries"] == {"Glossary": 120}
    assert out["freshness_summary"] == {"active": 100, "stale": 20}

    entry = search_item_to_entry(
        {
            "node_id": "n2",
            "node_type": "Glossary",
            "title": "过期术语",
            "content": "内容",
            "freshness": "stale",
            "created_at": "2026-12-01T00:00:00+00:00",
            "updated_at": "2026-12-02T00:00:00+00:00",
        },
        project_id=pid,
    )
    assert entry["freshness"] == "stale"
    assert entry["created_at"] == "2026-12-01T00:00:00+00:00"
    assert entry["updated_at"] == "2026-12-02T00:00:00+00:00"


@pytest.mark.asyncio
async def test_attach_actor_names_resolves_user_ids():
    uid = uuid.uuid4()
    rid = uuid.uuid4()

    class FakeResult:
        def all(self):
            return [SimpleNamespace(id=uid, username="alice"), SimpleNamespace(id=rid, username="bob")]

    class FakeSession:
        async def execute(self, _stmt):
            return FakeResult()

    payload = {
        "batches": [
            {
                "batch_id": "b1",
                "submitted_by": str(uid),
                "reviewed_by": str(rid),
            }
        ]
    }
    out = await attach_actor_names(FakeSession(), payload)
    batch = out["batches"][0]
    assert batch["submitted_by"] == str(uid)
    assert batch["submitted_by_name"] == "alice"
    assert batch["reviewed_by"] == str(rid)
    assert batch["reviewed_by_name"] == "bob"
