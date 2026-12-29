"""knowledge-service 集成测试：真实 PG17+AGE+knowledge schema，embedding mock。"""

from __future__ import annotations

import json
import time
import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta

from reqradar.knowledge_svc.application.internal_auth import build_signed_headers
from reqradar.knowledge_svc.application.principal import PrincipalContext

BASE = "/internal/v2/knowledge"


def _principal(project_id: uuid.UUID, role: str = "pm", **kw) -> PrincipalContext:
    return PrincipalContext(
        actor_id=kw.pop("actor_id", "user-1"),
        role=role,
        project_scope=frozenset({project_id}),
        display_name=kw.pop("display_name", "Tester"),
        caller_service=kw.pop("caller_service", "api-service"),
        **kw,
    )


def _call(
    client,
    settings,
    method: str,
    path: str,
    principal: PrincipalContext,
    *,
    payload=None,
    params: dict | None = None,
    credential: str | None = None,
    service_id: str | None = None,
):
    if service_id is None:
        service_id = principal.caller_service or "api-service"
    if credential is None:
        credential = {
            "api-service": "api-secret",
            "cognitive-rt": "cognitive-secret",
            "integration-service": "integration-secret",
            "ingestion-service": "ingestion-secret",
        }.get(service_id, "api-secret")
    query = urllib.parse.urlencode(params, doseq=True) if params else ""
    escaped = urllib.parse.quote(path, safe="/-._~")
    body = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if payload is not None
        else b""
    )
    headers = build_signed_headers(
        principal,
        method=method,
        path=escaped,
        query=query,
        body=body,
        service_id=service_id,
        credential=credential,
        settings=settings,
    )
    if payload is not None:
        headers["Content-Type"] = "application/json"
    url = path + (("?" + query) if query else "")
    if method == "GET":
        return client.get(url, headers=headers)
    if method == "POST":
        return client.post(url, headers=headers, content=body)
    if method == "PUT":
        return client.put(url, headers=headers, content=body)
    raise ValueError(method)


def _submit_node(
    client,
    settings,
    principal,
    project_id,
    *,
    entity_type,
    title,
    content,
    properties,
    tags=None,
    operation_id=None,
    batch_type="submit_knowledge",
    source=None,
):
    return _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        principal,
        payload={
            "project_id": str(project_id),
            "batch_type": batch_type,
            "operation_id": operation_id or f"op-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": entity_type,
                    "payload": {
                        "title": title,
                        "content": content,
                        "properties": properties,
                        "tags": tags or [],
                        "source": source or {},
                    },
                }
            ],
        },
    )


def _approve(client, settings, principal, batch_id, comment="ok"):
    return _call(
        client,
        settings,
        "POST",
        f"{BASE}/batches/{batch_id}/approve",
        principal,
        payload={"review_comment": comment},
    )


def _wait_vector_ready(client, settings, principal, node_id, timeout=8.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        resp = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", principal)
        assert resp.status_code == 200, resp.text
        last = resp.json()
        if last.get("vector_ready"):
            return last
        time.sleep(0.15)
    return last


def test_submit_approve_async_embed_search_audit_flow(client, settings, project_id):
    pm = _principal(project_id)
    op_id = f"op-{uuid.uuid4()}"
    payload = dict(
        entity_type="Glossary",
        title="访问令牌",
        content="用于身份认证的短期令牌",
        properties={"term": "访问令牌", "definition": "用于身份认证的短期令牌"},
        tags=["auth"],
        operation_id=op_id,
    )
    resp = _submit_node(client, settings, pm, project_id, **payload)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["status"] == "pending_review"
    assert data["decision"] is None
    batch_id = data["batch_id"]

    # 幂等重放返回同一批次
    replay = _submit_node(client, settings, pm, project_id, **payload)
    assert replay.status_code == 200
    assert replay.json()["batch_id"] == batch_id

    pending = _call(
        client, settings, "GET", f"{BASE}/pending", pm, params={"project_id": str(project_id)}
    )
    assert pending.status_code == 200
    pending_data = pending.json()
    assert pending_data["total"] >= 1
    assert any(b["batch_id"] == batch_id for b in pending_data["batches"])
    assert "summary" in pending_data and "by_project" in pending_data["summary"]

    approved = _approve(client, settings, pm, batch_id)
    assert approved.status_code == 200, approved.text
    approved_data = approved.json()
    assert approved_data["status"] == "approved"
    assert len(approved_data["created"]) == 1
    node_id = approved_data["created"][0]["node_id"]

    node = _wait_vector_ready(client, settings, pm, node_id)
    assert node["vector_ready"] is True
    assert node["type"] == "Glossary"
    assert node["project_id"] == str(project_id)
    assert node["status"] == "approved"
    assert node["freshness"] == "active"
    assert node["confidence_score"] == 0.9
    assert node["quality"]["human_verified"] is True
    assert node["quality"]["confidence_basis"] == "human_confirmed"
    assert node["source"]["origin"] == "user"
    assert node["source"]["project_id"] == str(project_id)
    assert node["source"]["created_by"] == "user-1"
    assert node["created_by"] == "user-1"

    search = _call(
        client,
        settings,
        "POST",
        f"{BASE}/search",
        pm,
        payload={"project_id": str(project_id), "query": "访问令牌", "top_k": 5},
    )
    assert search.status_code == 200, search.text
    search_data = search.json()
    assert search_data["degraded"] is False
    assert search_data["candidates_total"] >= 1
    hit = next(item for item in search_data["fused"] if item["node_id"] == node_id)
    assert hit["rank_score"] is not None
    assert hit["rank_score_kind"] in {"rrf", "rerank"}
    assert hit["score_kind"] in {"vector", "fulltext", "exact"}
    assert isinstance(search_data["query_terms"], list)

    audit = _call(
        client,
        settings,
        "GET",
        f"{BASE}/audit",
        pm,
        params={"project_id": str(project_id)},
    )
    assert audit.status_code == 200
    actions = {item["action"] for item in audit.json()["items"]}
    assert {"submit", "approve", "write"} <= actions

    listed = _call(
        client, settings, "GET", f"{BASE}/nodes", pm, params={"project_id": str(project_id)}
    )
    assert listed.status_code == 200
    assert any(item["node_id"] == node_id for item in listed.json()["items"])


def test_batch_lookup_by_operation_and_detail_created(client, settings, project_id):
    pm = _principal(project_id)
    op_id = f"op-lookup-{uuid.uuid4()}"
    submitted = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="Glossary",
        title="限价",
        content="药品价格上限",
        properties={"term": "限价", "definition": "药品价格上限"},
        operation_id=op_id,
    )
    assert submitted.status_code == 200, submitted.text
    batch_id = submitted.json()["batch_id"]
    assert submitted.json()["submission_id"]
    lookup = _call(
        client,
        settings,
        "GET",
        f"{BASE}/batches/by-operation/{op_id}",
        pm,
        params={"project_id": str(project_id)},
    )
    assert lookup.status_code == 200, lookup.text
    lookup_data = lookup.json()
    assert lookup_data["batch_id"] == batch_id
    assert lookup_data["operation_id"] == op_id
    assert lookup_data["items"][0]["payload"]["title"] == "限价"
    assert lookup_data["items"][0]["diff"]["kind"] == "create"
    assert lookup_data["created"] == []

    approved = _approve(client, settings, pm, batch_id)
    assert approved.status_code == 200, approved.text
    detail = _call(client, settings, "GET", f"{BASE}/batches/{batch_id}", pm)
    assert detail.status_code == 200
    detail_data = detail.json()
    assert len(detail_data["created"]) == 1
    assert detail_data["created"][0]["title"] == "限价"
    assert detail_data["edges_created"] == 0

    missing = _call(
        client,
        settings,
        "GET",
        f"{BASE}/batches/by-operation/op-does-not-exist",
        pm,
        params={"project_id": str(project_id)},
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "BATCH_NOT_FOUND"


def test_internal_auth_forgery_and_cross_project_denied(client, settings, project_id):
    # 裸 Principal 头不可信
    resp = client.get(
        f"{BASE}/whoami",
        headers={
            "X-Principal-User-Id": "attacker",
            "X-Principal-Role": "admin",
            "X-Principal-Project-Scope": "*",
        },
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHORIZED"

    # 伪造签名
    pm = _principal(project_id)
    bad = _call(client, settings, "GET", f"{BASE}/whoami", pm, credential="wrong-secret")
    assert bad.status_code == 401

    other = _principal(uuid.uuid4())
    denied = _call(
        client,
        settings,
        "POST",
        f"{BASE}/search",
        other,
        payload={"project_id": str(project_id), "query": "x"},
    )
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "PROJECT_FORBIDDEN"

    denied_node = _call(
        client,
        settings,
        "GET",
        f"{BASE}/nodes/{uuid.uuid4()}",
        other,
    )
    assert denied_node.status_code == 404

    readonly = _principal(project_id, role="pm", read_only=True)
    denied_submit = _submit_node(
        client,
        settings,
        readonly,
        project_id,
        entity_type="Glossary",
        title="x",
        content="y",
        properties={"term": "x", "definition": "y"},
    )
    assert denied_submit.status_code == 403
    assert denied_submit.json()["error"]["code"] == "READ_ONLY_FORBIDDEN"

    dev = _principal(project_id, role="dev")
    denied_profile = _submit_node(
        client,
        settings,
        dev,
        project_id,
        entity_type="ProjectProfile",
        title="p",
        content="c",
        properties={
            "name": "p",
            "description": "d",
            "tech_stack": ["python"],
            "architecture": "mono",
        },
    )
    assert denied_profile.status_code == 403
    assert denied_profile.json()["error"]["code"] == "SUBMIT_FORBIDDEN"

    # dev 可提交但不可审批
    submitted = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="Glossary",
        title="待审",
        content="内容",
        properties={"term": "待审", "definition": "内容"},
    )
    batch_id = submitted.json()["batch_id"]
    denied_review = _approve(client, settings, dev, batch_id)
    assert denied_review.status_code == 403
    assert denied_review.json()["error"]["code"] == "REVIEW_FORBIDDEN"


def test_graph_queries_and_edge_endpoint_validation(client, settings, project_id):
    pm = _principal(project_id)
    sync_agent = PrincipalContext(
        actor_id="system:requirement-sync",
        role="service",
        project_scope=frozenset({project_id}),
        caller_service="cognitive-rt",
    )
    req_resp = _submit_node(
        client,
        settings,
        sync_agent,
        project_id,
        entity_type="Requirement",
        title="用户登录需求",
        content="支持账号密码登录",
        properties={"priority": "P0", "module": "auth", "external_id": f"REQ-{uuid.uuid4()}"},
        batch_type="sync_requirement",
        source={"origin": "import", "release_id": str(uuid.uuid4())},
    )
    assert req_resp.status_code == 200, req_resp.text
    req_node = _approve(client, settings, pm, req_resp.json()["batch_id"]).json()["created"][0][
        "node_id"
    ]

    code_resp = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="CodeSnippet",
        title="LoginService",
        content="登录服务实现",
        properties={
            "name": "LoginService",
            "type": "class",
            "responsibility": "处理用户登录鉴权",
            "file_path": "src/auth/login.py",
            "language": "python",
        },
    )
    code_node = _approve(client, settings, pm, code_resp.json()["batch_id"]).json()["created"][0][
        "node_id"
    ]

    edge_resp = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "update_requirement_relations",
            "operation_id": f"edge-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "edge",
                    "action": "create",
                    "entity_type": "implements",
                    "payload": {"from_ref": req_node, "to_ref": code_node, "properties": {}},
                }
            ],
        },
    )
    assert edge_resp.status_code == 200, edge_resp.text
    approved_edge = _approve(client, settings, pm, edge_resp.json()["batch_id"])
    assert approved_edge.status_code == 200, approved_edge.text
    assert approved_edge.json()["edges_created"] == 1

    neighbors = _call(
        client,
        settings,
        "GET",
        f"{BASE}/graph/neighbors",
        pm,
        params={
            "project_id": str(project_id),
            "node_id": req_node,
            "edge_type": "implements",
            "depth": 1,
        },
    )
    assert neighbors.status_code == 200, neighbors.text
    assert any(item["node_id"] == code_node for item in neighbors.json()["items"])

    path = _call(
        client,
        settings,
        "GET",
        f"{BASE}/graph/path",
        pm,
        params={
            "project_id": str(project_id),
            "from_id": req_node,
            "to_id": code_node,
            "max_depth": 2,
        },
    )
    assert path.status_code == 200, path.text
    assert path.json()["total"] >= 1
    assert len(path.json()["paths"][0]["nodes"]) == 2

    subgraph = _call(
        client,
        settings,
        "GET",
        f"{BASE}/graph/subgraph",
        pm,
        params={"project_id": str(project_id), "node_id": req_node, "depth": 1},
    )
    assert subgraph.status_code == 200
    assert len(subgraph.json()["nodes"]) >= 2
    assert len(subgraph.json()["edges"]) >= 1

    traverse = _call(
        client,
        settings,
        "POST",
        f"{BASE}/graph/traverse",
        pm,
        payload={
            "project_id": str(project_id),
            "node_id": req_node,
            "edge_types": ["implements"],
            "depth": 1,
        },
    )
    assert traverse.status_code == 200
    assert any(item["node_id"] == code_node for item in traverse.json()["items"])

    # 图可视化项目级接口：节点页 + 需求关系树 + 总览统计
    graph_page = _call(
        client, settings, "GET", f"{BASE}/graph", pm, params={"project_id": str(project_id)}
    )
    assert graph_page.status_code == 200, graph_page.text
    graph_data = graph_page.json()
    assert graph_data["total"] >= 2
    assert graph_data["has_more"] is False
    graph_ids = {n["node_id"] for n in graph_data["nodes"]}
    assert {req_node, code_node} <= graph_ids
    assert any(e["edge_type"] == "implements" for e in graph_data["edges"])
    sample = next(n for n in graph_data["nodes"] if n["node_id"] == req_node)
    assert "content_preview" in sample and "vector_ready" in sample

    filtered = _call(
        client,
        settings,
        "GET",
        f"{BASE}/graph",
        pm,
        params={"project_id": str(project_id), "node_types": ["Requirement"]},
    )
    assert filtered.status_code == 200
    assert {n["type"] for n in filtered.json()["nodes"]} == {"Requirement"}
    assert filtered.json()["edges"] == []

    q_graph = _call(
        client,
        settings,
        "GET",
        f"{BASE}/graph",
        pm,
        params={"project_id": str(project_id), "q": "用户登录"},
    )
    assert q_graph.status_code == 200
    assert any(n["node_id"] == req_node for n in q_graph.json()["nodes"])

    graph_explorer = _call(
        client,
        settings,
        "GET",
        f"{BASE}/graph/explorer",
        pm,
        params={"project_id": str(project_id), "status": "all"},
    )
    assert graph_explorer.status_code == 200, graph_explorer.text
    explorer_data = graph_explorer.json()
    assert explorer_data["total"] >= 2
    assert explorer_data["returned"] == len(explorer_data["nodes"])
    assert explorer_data["truncated"] is False
    assert {n["node_id"] for n in explorer_data["nodes"]} >= {req_node, code_node}
    assert any(e["edge_type"] == "implements" for e in explorer_data["edges"])

    tree = _call(
        client,
        settings,
        "GET",
        f"{BASE}/graph/tree",
        pm,
        params={"project_id": str(project_id)},
    )
    assert tree.status_code == 200, tree.text
    tree_data = tree.json()
    assert any(r["node_id"] == req_node for r in tree_data["requirements"])
    assert any(a["node_id"] == code_node for a in tree_data["assets"])
    assert any(link["edge_type"] == "implements" for link in tree_data["links"])

    overview = _call(
        client,
        settings,
        "GET",
        f"{BASE}/overview",
        pm,
        params={"project_id": str(project_id)},
    )
    assert overview.status_code == 200, overview.text
    ov = overview.json()
    assert ov["nodes"]["by_type"].get("Requirement", 0) >= 1
    assert ov["nodes"]["by_type"].get("CodeSnippet", 0) >= 1
    assert ov["edges"]["total"] >= 1
    assert ov["edges"]["by_type"].get("implements", 0) >= 1
    assert ov["quality"]["total_nodes"] == ov["nodes"]["total"]
    assert ov["quality"]["orphan_nodes"] >= 0
    assert 0 <= ov["embeddings"]["ready"] <= ov["embeddings"]["total"]
    assert isinstance(ov["health"]["embedding"]["ok"], bool)
    assert isinstance(ov["recent_changes"], list)

    other_pid = uuid.uuid4()
    other_ov = _call(
        client,
        settings,
        "GET",
        f"{BASE}/overview",
        _principal(other_pid),
        params={"project_id": str(other_pid)},
    )
    assert other_ov.status_code == 200
    assert other_ov.json()["nodes"]["total"] == 0
    assert other_ov.json()["edges"]["total"] == 0

    # 非法边端点：implements 不允许 CodeSnippet -> Requirement，提交时即拒绝
    bad_edge = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "update_requirement_relations",
            "operation_id": f"bad-edge-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "edge",
                    "action": "create",
                    "entity_type": "implements",
                    "payload": {"from_ref": code_node, "to_ref": req_node, "properties": {}},
                }
            ],
        },
    )
    assert bad_edge.status_code == 400
    assert bad_edge.json()["error"]["code"] == "INVALID_INPUT"

    # 无法解析的临时引用同样在提交时拒绝
    bad_ref = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "update_requirement_relations",
            "operation_id": f"bad-ref-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "edge",
                    "action": "create",
                    "entity_type": "relates_to",
                    "payload": {"from_ref": "missing-ref", "to_ref": req_node, "properties": {}},
                }
            ],
        },
    )
    assert bad_ref.status_code == 400
    assert bad_ref.json()["error"]["code"] == "INVALID_INPUT"


def test_reject_profile_update_and_state_errors(client, settings, project_id):
    pm = _principal(project_id)
    submitted = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="Glossary",
        title="待拒绝",
        content="内容",
        properties={"term": "待拒绝", "definition": "内容"},
    )
    batch_id = submitted.json()["batch_id"]
    empty_reject = _call(
        client,
        settings,
        "POST",
        f"{BASE}/batches/{batch_id}/reject",
        pm,
        payload={"review_comment": ""},
    )
    assert empty_reject.status_code == 422
    rejected = _call(
        client,
        settings,
        "POST",
        f"{BASE}/batches/{batch_id}/reject",
        pm,
        payload={"review_comment": "证据不足"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["created"] == []
    approve_rejected = _approve(client, settings, pm, batch_id)
    assert approve_rejected.status_code == 409
    assert approve_rejected.json()["error"]["code"] == "CONFLICT"

    profile_payload = {
        "project_id": str(project_id),
        "operation_id": f"profile-{uuid.uuid4()}",
        "name": "ReqRadar",
        "description": "需求认知系统",
        "tech_stack": ["python", "fastapi"],
        "architecture": "microservices",
        "tags": ["profile"],
    }
    created = _call(client, settings, "PUT", f"{BASE}/profile", pm, payload=profile_payload)
    assert created.status_code == 200, created.text
    created_batch = created.json()["batch_id"]
    created_items = created.json()["items"]
    assert created_items[0]["action"] == "create"
    profile_approve = _approve(client, settings, pm, created_batch)
    assert profile_approve.status_code == 200
    profile_node_id = profile_approve.json()["created"][0]["node_id"]

    got = _call(
        client, settings, "GET", f"{BASE}/profile", pm, params={"project_id": str(project_id)}
    )
    assert got.status_code == 200
    profile = got.json()["profile"]
    assert profile["node_id"] == profile_node_id
    assert profile["properties"]["description"] == "需求认知系统"

    update_payload = dict(profile_payload)
    update_payload["operation_id"] = f"profile-{uuid.uuid4()}"
    update_payload["description"] = "更新后的描述"
    updated = _call(client, settings, "PUT", f"{BASE}/profile", pm, payload=update_payload)
    assert updated.status_code == 200, updated.text
    update_items = updated.json()["items"]
    assert update_items[0]["action"] == "update"
    assert update_items[0]["payload"]["node_id"] == profile_node_id
    updated_approve = _approve(client, settings, pm, updated.json()["batch_id"])
    assert updated_approve.status_code == 200, updated_approve.text
    got2 = _call(
        client, settings, "GET", f"{BASE}/profile", pm, params={"project_id": str(project_id)}
    )
    profile2 = got2.json()["profile"]
    assert profile2["node_id"] == profile_node_id
    assert profile2["properties"]["description"] == "更新后的描述"
    assert profile2["version"] == 2


def test_health_fail_fast_on_missing_graph(session_factory, settings):
    from fastapi.testclient import TestClient

    from services.knowledge.app import create_app

    bad_settings = settings.model_copy(update={"AGE_GRAPH_NAME": "missing_graph_xyz"})
    app = create_app(
        session_factory=session_factory, settings=bad_settings, run_startup_checks=False
    )
    with TestClient(app) as client:
        resp = client.get("/health")
        assert resp.status_code == 503
        body = resp.json()
        assert body["status"] == "unhealthy"
        assert body["checks"]["age_graph"]["ok"] is False
        assert body["checks"]["age_labels"]["ok"] is False


def test_requirement_projection_sync_idempotent_update_relation_archive(
    client, settings, project_id
):
    pm = _principal(project_id)
    sync_agent = PrincipalContext(
        actor_id="system:requirement-sync",
        role="service",
        project_scope=frozenset({project_id}),
        caller_service="cognitive-rt",
    )
    external_id = f"release-{uuid.uuid4()}"
    release_id = str(uuid.uuid4())
    document_id = str(uuid.uuid4())
    source_document_id = str(uuid.uuid4())
    op1 = f"sync-{uuid.uuid4()}"
    payload = {
        "project_id": str(project_id),
        "operation_id": op1,
        "external_id": external_id,
        "title": "需求 A",
        "content": "支持邮箱登录",
        "priority": "P1",
        "module": "auth",
        "release_id": release_id,
        "document_id": document_id,
        "source_document_id": source_document_id,
        "doc_ref": {"raw_context_id": "rc-integration-1", "content_hash": "hash-1"},
        "doc_refs": [{"raw_context_id": "rc-integration-2", "content_hash": "hash-2"}],
        "evidence": [{"evidence_id": "ev-integration-1", "kind": "requirement_doc"}],
        "tags": ["login"],
    }
    first = _call(
        client, settings, "POST", f"{BASE}/requirements/sync", sync_agent, payload=payload
    )
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "pending_review"
    batch1 = first.json()["batch_id"]
    # 同 operation_id 重放幂等
    replay = _call(
        client, settings, "POST", f"{BASE}/requirements/sync", sync_agent, payload=payload
    )
    assert replay.status_code == 200
    assert replay.json()["batch_id"] == batch1
    approved1 = _approve(client, settings, pm, batch1)
    assert approved1.status_code == 200, approved1.text
    node1 = approved1.json()["created"][0]["node_id"]
    detail1 = _wait_vector_ready(client, settings, pm, node1)
    assert detail1["type"] == "Requirement"
    assert detail1["properties"]["external_id"] == external_id
    assert detail1["properties"]["priority"] == "P1"
    assert detail1["properties"]["module"] == "auth"
    assert detail1["properties"]["source_document_id"] == source_document_id
    assert detail1["source"]["release_id"] == release_id
    assert detail1["source"]["document_id"] == document_id
    assert detail1["source"]["doc_ref"]["raw_context_id"] == "rc-integration-1"
    assert detail1["source"]["doc_refs"][0]["raw_context_id"] == "rc-integration-2"
    assert detail1["source"]["evidence"][0]["evidence_id"] == "ev-integration-1"
    assert detail1["source"]["origin"] == "import"

    # 同一 external_id 再次同步 -> 更新同一投影节点
    payload_update = dict(payload)
    payload_update["operation_id"] = f"sync-{uuid.uuid4()}"
    payload_update["content"] = "支持邮箱登录 + 限流"
    second = _call(
        client, settings, "POST", f"{BASE}/requirements/sync", sync_agent, payload=payload_update
    )
    assert second.status_code == 200, second.text
    assert second.json()["items"][0]["action"] == "update"
    assert second.json()["items"][0]["payload"]["node_id"] == node1
    pending_detail = _call(
        client, settings, "GET", f"{BASE}/batches/{second.json()['batch_id']}", pm
    )
    assert pending_detail.status_code == 200, pending_detail.text
    pending_body = pending_detail.json()
    assert node1 in pending_body["targets"]
    update_diff = pending_body["items"][0]["diff"]
    assert update_diff["kind"] == "update"
    assert update_diff.get("historical") is not True
    assert any(change["field"] == "content" for change in update_diff["changes"])
    approved2 = _approve(client, settings, pm, second.json()["batch_id"])
    assert approved2.status_code == 200, approved2.text
    detail2 = _call(client, settings, "GET", f"{BASE}/nodes/{node1}", pm).json()
    assert detail2["content"] == "支持邮箱登录 + 限流"
    assert detail2["version"] == 2

    # 新版本 release -> 新投影节点 + supersedes 边指向旧节点
    new_external_id = f"release-{uuid.uuid4()}"
    third_payload = {
        "project_id": str(project_id),
        "operation_id": f"sync-{uuid.uuid4()}",
        "external_id": new_external_id,
        "title": "需求 A v2",
        "content": "支持邮箱登录 + 限流 + 审计",
        "priority": "P1",
        "module": "auth",
        "release_id": str(uuid.uuid4()),
        "supersedes_external_id": external_id,
    }
    third = _call(
        client, settings, "POST", f"{BASE}/requirements/sync", sync_agent, payload=third_payload
    )
    assert third.status_code == 200, third.text
    third_replay = _call(
        client, settings, "POST", f"{BASE}/requirements/sync", sync_agent, payload=third_payload
    )
    assert third_replay.status_code == 200, third_replay.text
    assert third_replay.json()["batch_id"] == third.json()["batch_id"]
    approved3 = _approve(client, settings, pm, third.json()["batch_id"])
    assert approved3.status_code == 200, approved3.text
    assert approved3.json()["edges_created"] == 1
    node2 = approved3.json()["created"][0]["node_id"]
    path = _call(
        client,
        settings,
        "GET",
        f"{BASE}/graph/path",
        pm,
        params={
            "project_id": str(project_id),
            "from_id": node2,
            "to_id": node1,
            "edge_type": "supersedes",
            "max_depth": 2,
        },
    )
    assert path.status_code == 200, path.text
    assert path.json()["total"] >= 1

    # 废弃归档：保留节点与审计，不物理删除
    archive_payload = {
        "project_id": str(project_id),
        "operation_id": f"archive-{uuid.uuid4()}",
        "external_id": external_id,
        "archived": True,
    }
    archived = _call(
        client, settings, "POST", f"{BASE}/requirements/sync", sync_agent, payload=archive_payload
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["status"] == "archived"
    archived_detail = _call(client, settings, "GET", f"{BASE}/nodes/{node1}", pm)
    assert archived_detail.status_code == 200
    assert archived_detail.json()["status"] == "archived"
    assert archived_detail.json()["is_deleted"] is True

    # 已归档投影禁止被非归档同步自动恢复
    payload_again = dict(payload_update)
    payload_again["operation_id"] = f"sync-{uuid.uuid4()}"
    conflict = _call(
        client, settings, "POST", f"{BASE}/requirements/sync", sync_agent, payload=payload_again
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "REQUIREMENT_PROJECTION_ARCHIVED"

    audit = _call(
        client,
        settings,
        "GET",
        f"{BASE}/audit",
        pm,
        params={"project_id": str(project_id), "action": "archive"},
    )
    assert audit.status_code == 200
    assert any(item["target_id"] == node1 for item in audit.json()["items"])


def test_requirement_new_version_supersedes_pending_projection(client, settings, project_id):
    pm = _principal(project_id)
    sync_agent = PrincipalContext(
        actor_id="system:requirement-sync",
        role="service",
        project_scope=frozenset({project_id}),
        caller_service="cognitive-rt",
    )
    v1_external_id = f"release-pending-{uuid.uuid4()}"
    v1_payload = {
        "project_id": str(project_id),
        "operation_id": f"sync-v1-{uuid.uuid4()}",
        "external_id": v1_external_id,
        "title": "待审旧版本需求",
        "content": "旧版本正文",
        "priority": "P2",
        "module": "auth",
        "release_id": str(uuid.uuid4()),
    }
    first = _call(
        client, settings, "POST", f"{BASE}/requirements/sync", sync_agent, payload=v1_payload
    )
    assert first.status_code == 200, first.text
    batch_v1 = first.json()["batch_id"]
    assert first.json()["status"] == "pending_review"

    v2_payload = {
        "project_id": str(project_id),
        "operation_id": f"sync-v2-{uuid.uuid4()}",
        "external_id": f"release-new-{uuid.uuid4()}",
        "title": "新版本需求",
        "content": "新版本正文",
        "priority": "P1",
        "module": "auth",
        "release_id": str(uuid.uuid4()),
        "supersedes_external_id": v1_external_id,
    }
    second = _call(
        client, settings, "POST", f"{BASE}/requirements/sync", sync_agent, payload=v2_payload
    )
    assert second.status_code == 200, second.text
    body_v2 = second.json()
    assert body_v2["status"] == "pending_review"
    assert body_v2["items"][0]["action"] == "create"
    assert body_v2["items"][0]["payload"]["properties"]["supersedes_external_id"] == v1_external_id
    assert body_v2.get("supersedes_skipped_pending") is True
    replay = _call(
        client, settings, "POST", f"{BASE}/requirements/sync", sync_agent, payload=v2_payload
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["batch_id"] == body_v2["batch_id"]
    assert replay.json()["status"] == "pending_review"
    assert replay.json().get("supersedes_skipped_pending") is True

    old_batch = _call(client, settings, "GET", f"{BASE}/batches/{batch_v1}", pm)
    assert old_batch.status_code == 200
    assert old_batch.json()["status"] == "rejected"
    assert "supersedes" in (old_batch.json().get("review_comment") or "")

    approved = _approve(client, settings, pm, body_v2["batch_id"])
    assert approved.status_code == 200, approved.text
    assert approved.json()["edges_created"] == 0
    node_id = approved.json()["created"][0]["node_id"]
    detail = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm)
    assert detail.status_code == 200
    assert detail.json()["properties"]["supersedes_external_id"] == v1_external_id
    assert detail.json()["status"] == "approved"


def test_requirement_supersede_conflicts_with_mixed_pending_batch(client, settings, project_id):
    pm = _principal(project_id)
    sync_agent = PrincipalContext(
        actor_id="system:requirement-sync",
        role="service",
        project_scope=frozenset({project_id}),
        caller_service="cognitive-rt",
    )
    old_external_id = f"release-mixed-old-{uuid.uuid4()}"
    mixed = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        sync_agent,
        payload={
            "project_id": str(project_id),
            "batch_type": "submit_knowledge",
            "operation_id": f"mixed-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": "Requirement",
                    "payload": {
                        "title": "旧版本候选",
                        "content": "旧版本正文",
                        "properties": {
                            "priority": "P2",
                            "module": "auth",
                            "external_id": old_external_id,
                        },
                        "ref": "old-req",
                    },
                },
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": "Requirement",
                    "payload": {
                        "title": "同批次新需求",
                        "content": "应保留的正文",
                        "properties": {
                            "priority": "P2",
                            "module": "auth",
                            "external_id": f"release-keep-{uuid.uuid4()}",
                        },
                        "ref": "keep-req",
                    },
                },
            ],
        },
    )
    assert mixed.status_code == 200, mixed.text
    mixed_batch_id = mixed.json()["batch_id"]
    v2 = _call(
        client,
        settings,
        "POST",
        f"{BASE}/requirements/sync",
        sync_agent,
        payload={
            "project_id": str(project_id),
            "operation_id": f"sync-mixed-v2-{uuid.uuid4()}",
            "external_id": f"release-mixed-new-{uuid.uuid4()}",
            "title": "新版本需求",
            "content": "新版本正文",
            "priority": "P1",
            "module": "auth",
            "release_id": str(uuid.uuid4()),
            "supersedes_external_id": old_external_id,
        },
    )
    assert v2.status_code == 409, v2.text
    assert v2.json()["error"]["code"] == "SUPERSEDED_REQUIREMENT_MIXED_PENDING"
    still_pending = _call(
        client, settings, "GET", f"{BASE}/batches/{mixed_batch_id}", pm
    )
    assert still_pending.status_code == 200
    assert still_pending.json()["status"] == "pending_review"


def test_embedding_state_migration_and_consistency(session_factory, settings):
    import asyncio

    from sqlalchemy import select

    from reqradar.knowledge_svc.embedding.consistency import (
        compute_profile_signature,
        sync_embedding_state,
    )
    from reqradar.knowledge_svc.knowledge.models import EmbeddingState

    profile = f"test_profile_{uuid.uuid4().hex[:8]}"
    test_settings = settings.model_copy(
        update={"EMBEDDING_PROFILE": profile, "EMBEDDING_PROFILE_VERSION": "v-test"}
    )
    health = {
        "profile": profile,
        "provider": "local",
        "model": "fake-model",
        "dimension": 1024,
        "version": "v-test",
    }
    expected_sig = compute_profile_signature(profile, health, "v-test")

    async def _run():
        first = await sync_embedding_state(session_factory, test_settings, health_data=health)
        assert first["signature"] == expected_sig
        second = await sync_embedding_state(session_factory, test_settings, health_data=health)
        assert second["action"] == "unchanged"
        assert second["changed"] is False
        changed_health = dict(health, model="fake-model-v2")
        third = await sync_embedding_state(
            session_factory, test_settings, health_data=changed_health
        )
        assert third["action"] == "changed"
        assert third["changed"] is True
        async with session_factory() as session:
            rows = (
                (
                    await session.execute(
                        select(EmbeddingState)
                        .where(EmbeddingState.profile_id == profile)
                        .order_by(EmbeddingState.detected_at.asc())
                    )
                )
                .scalars()
                .all()
            )
        assert len(rows) == 2
        assert rows[0].signature == expected_sig
        assert rows[0].dimension == 1024
        assert rows[0].version == "v-test"
        assert rows[1].model == "fake-model-v2"

    asyncio.run(_run())


def test_reindex_api_and_task_claim_cas(
    client, settings, project_id, session_factory, fake_embedding
):
    import asyncio

    from sqlalchemy import delete, select

    from reqradar.knowledge_svc.indexing.background_tasks import (
        _claim_task,
        create_task_record,
        reconcile_orphan_tasks,
    )
    from reqradar.knowledge_svc.indexing.models import ReindexTask
    from reqradar.knowledge_svc.knowledge.models import NodeEmbedding

    pm = _principal(project_id)
    resp = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="Glossary",
        title="重嵌节点",
        content="重嵌内容",
        properties={"term": "重嵌节点", "definition": "重嵌内容"},
    )
    node_id = _approve(client, settings, pm, resp.json()["batch_id"]).json()["created"][0][
        "node_id"
    ]
    _wait_vector_ready(client, settings, pm, node_id)

    # 删除向量后通过 API 触发节点级补向量
    async def _drop_vectors():
        async with session_factory() as session:
            await session.execute(
                delete(NodeEmbedding).where(NodeEmbedding.node_id == uuid.UUID(node_id))
            )
            await session.commit()

    asyncio.run(_drop_vectors())
    detail = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm).json()
    assert detail["vector_ready"] is False

    reindex = _call(
        client,
        settings,
        "POST",
        f"{BASE}/reindex",
        pm,
        payload={"project_id": str(project_id), "node_ids": [node_id]},
    )
    assert reindex.status_code == 200, reindex.text
    task_id = reindex.json()["task_id"]
    deadline = time.time() + 8
    status = None
    while time.time() < deadline:
        task = _call(client, settings, "GET", f"{BASE}/reindex/{task_id}", pm)
        assert task.status_code == 200, task.text
        status = task.json()["status"]
        if status in {"done", "failed"}:
            break
        time.sleep(0.15)
    assert status == "done"
    assert _wait_vector_ready(client, settings, pm, node_id)["vector_ready"] is True

    # DB 原子抢占 CAS + 孤儿任务对账
    async def _claim_and_reconcile():
        task_id_scope = await create_task_record(
            project_id, "user-1", None, session_factory=session_factory
        )
        assert await _claim_task(task_id_scope, session_factory=session_factory) is True
        assert await _claim_task(task_id_scope, session_factory=session_factory) is False
        async with session_factory() as session:
            task = await session.get(ReindexTask, task_id_scope)
            assert task.status == "running"
        reconciled = await reconcile_orphan_tasks(
            session_factory=session_factory, embedding_client=fake_embedding
        )
        assert reconciled >= 1
        async with session_factory() as session:
            task = await session.get(ReindexTask, task_id_scope)
            assert task.status == "failed"
            assert "重启" in (task.error or "")
            rows = (
                (
                    await session.execute(
                        select(ReindexTask).where(ReindexTask.project_id == project_id)
                    )
                )
                .scalars()
                .all()
            )
            assert len(rows) >= 1

    asyncio.run(_claim_and_reconcile())


def test_wiki_references_protection_query(client, settings, project_id):
    pm = _principal(project_id)
    session_id = str(uuid.uuid4())
    source = {
        "origin": "analysis",
        "session_id": session_id,
        "wiki_revision": 3,
        "wiki_entry_id": str(uuid.uuid4()),
    }
    resp = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="Glossary",
        title="Wiki 提炼术语",
        content="来自 Runtime Wiki 的术语",
        properties={"term": "Wiki 提炼术语", "definition": "来自 Runtime Wiki 的术语"},
        source=source,
    )
    assert resp.status_code == 200, resp.text
    approved = _approve(client, settings, pm, resp.json()["batch_id"])
    assert approved.status_code == 200, approved.text
    node_id = approved.json()["created"][0]["node_id"]

    matched = _call(
        client,
        settings,
        "GET",
        f"{BASE}/wiki-references",
        pm,
        params={
            "project_id": str(project_id),
            "session_id": session_id,
            "wiki_revision": 3,
        },
    )
    assert matched.status_code == 200, matched.text
    data = matched.json()
    assert data["referenced"] is True
    assert node_id in data["node_ids"]

    unmatched = _call(
        client,
        settings,
        "GET",
        f"{BASE}/wiki-references",
        pm,
        params={
            "project_id": str(project_id),
            "session_id": session_id,
            "wiki_revision": 4,
        },
    )
    assert unmatched.status_code == 200
    assert unmatched.json()["referenced"] is False

    other = _principal(uuid.uuid4())
    denied = _call(
        client,
        settings,
        "GET",
        f"{BASE}/wiki-references",
        other,
        params={
            "project_id": str(project_id),
            "session_id": session_id,
            "wiki_revision": 3,
        },
    )
    assert denied.status_code == 403


def _submit_with_source(client, settings, principal, project_id, *, source, title="来源测试术语"):
    return _submit_node(
        client,
        settings,
        principal,
        project_id,
        entity_type="Glossary",
        title=title,
        content=f"{title} 内容",
        properties={"term": title, "definition": f"{title} 内容"},
        source=source,
    )


def test_governance_confidence_verify_freshness_and_supersedes(
    client, settings, project_id, session_factory
):
    import asyncio

    from sqlalchemy import update

    from reqradar.knowledge_svc.knowledge.models import KnowledgeNode

    pm = _principal(project_id)

    # 1) 来源确定性初始置信度 + quality
    user_resp = _submit_with_source(client, settings, pm, project_id, source={}, title="人工术语")
    assert user_resp.status_code == 200, user_resp.text
    user_batch = _approve(client, settings, pm, user_resp.json()["batch_id"])
    assert user_batch.status_code == 200, user_batch.text
    user_node_id = user_batch.json()["created"][0]["node_id"]
    user_node = _call(client, settings, "GET", f"{BASE}/nodes/{user_node_id}", pm).json()
    assert user_node["source"]["origin"] == "user"
    assert user_node["confidence_score"] == 0.9
    assert user_node["quality"]["human_verified"] is True
    assert user_node["quality"]["verification_count"] == 0
    assert user_node["quality"]["last_verified_at"]

    analysis_principal = PrincipalContext(
        actor_id="system:analysis-test",
        role="service",
        project_scope=frozenset({project_id}),
        caller_service="cognitive-rt",
    )
    analysis_no_ev = _submit_with_source(
        client,
        settings,
        analysis_principal,
        project_id,
        source={"origin": "analysis", "session_id": str(uuid.uuid4())},
        title="推断术语",
    )
    assert analysis_no_ev.status_code == 200, analysis_no_ev.text
    analysis_batch = _approve(client, settings, pm, analysis_no_ev.json()["batch_id"])
    analysis_node_id = analysis_batch.json()["created"][0]["node_id"]
    analysis_node = _call(client, settings, "GET", f"{BASE}/nodes/{analysis_node_id}", pm).json()
    assert analysis_node["confidence_score"] == 0.45
    assert analysis_node["quality"]["human_verified"] is False

    # 2) 人工验证提升置信度并记录 quality/audit
    verified = _call(
        client,
        settings,
        "POST",
        f"{BASE}/nodes/{analysis_node_id}/verify",
        pm,
        payload={"note": "人工复核通过"},
    )
    assert verified.status_code == 200, verified.text
    vdata = verified.json()
    assert vdata["confidence_score"] == 0.5
    assert vdata["quality"]["verification_count"] == 1
    assert vdata["quality"]["human_verified"] is True
    assert vdata["quality"]["last_verified_at"]
    assert vdata["version"] == 2

    # 3) freshness 后台标记：超期节点 -> stale，验证后恢复 active
    old_time = datetime.now(UTC) - timedelta(days=200)

    async def _age_node():
        from sqlalchemy import select

        async with session_factory() as session:
            node_row = (
                await session.execute(
                    select(KnowledgeNode).where(KnowledgeNode.id == uuid.UUID(analysis_node_id))
                )
            ).scalar_one()
            quality = dict(node_row.quality or {})
            quality["last_verified_at"] = old_time.isoformat()
            await session.execute(
                update(KnowledgeNode)
                .where(KnowledgeNode.id == uuid.UUID(analysis_node_id))
                .values(created_at=old_time, quality=quality)
            )
            await session.commit()

    asyncio.run(_age_node())
    admin = PrincipalContext(
        actor_id="admin-1",
        role="admin",
        project_scope=frozenset({project_id}),
        caller_service="api-service",
    )
    sweep = _call(
        client,
        settings,
        "POST",
        f"{BASE}/governance/mark-stale",
        admin,
        params={"project_id": str(project_id), "stale_after_days": 90},
    )
    assert sweep.status_code == 200, sweep.text
    assert analysis_node_id in sweep.json()["node_ids"]

    stale_node = _call(client, settings, "GET", f"{BASE}/nodes/{analysis_node_id}", pm).json()
    assert stale_node["freshness"] == "stale"
    assert stale_node["status"] == "approved"

    # stale 节点验证后恢复 active
    reverified = _call(
        client,
        settings,
        "POST",
        f"{BASE}/nodes/{analysis_node_id}/verify",
        pm,
        payload={"note": "复核后恢复"},
    )
    assert reverified.status_code == 200, reverified.text
    assert reverified.json()["freshness"] == "active"
    assert reverified.json()["confidence_score"] == 0.55

    # 非 admin/service 不允许执行 mark-stale
    denied_sweep = _call(
        client,
        settings,
        "POST",
        f"{BASE}/governance/mark-stale",
        pm,
        params={"project_id": str(project_id)},
    )
    assert denied_sweep.status_code == 403
    assert denied_sweep.json()["error"]["code"] == "GOVERNANCE_FORBIDDEN"

    # 4) supersedes 边审批通过 → 旧节点 freshness=superseded（不删除）
    new_resp = _submit_with_source(client, settings, pm, project_id, source={}, title="替代术语")
    new_node_id = _approve(client, settings, pm, new_resp.json()["batch_id"]).json()["created"][0][
        "node_id"
    ]
    edge_resp = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "submit_knowledge",
            "operation_id": f"op-supersede-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "edge",
                    "action": "create",
                    "entity_type": "supersedes",
                    "payload": {
                        "from_ref": new_node_id,
                        "to_ref": user_node_id,
                        "properties": {"reason": "新术语替代旧术语"},
                    },
                }
            ],
        },
    )
    assert edge_resp.status_code == 200, edge_resp.text
    edge_approved = _approve(client, settings, pm, edge_resp.json()["batch_id"])
    assert edge_approved.status_code == 200, edge_approved.text

    old_node = _call(client, settings, "GET", f"{BASE}/nodes/{user_node_id}", pm).json()
    assert old_node["freshness"] == "superseded"
    assert old_node["status"] == "approved"

    audit = _call(
        client,
        settings,
        "GET",
        f"{BASE}/audit",
        pm,
        params={"project_id": str(project_id), "action": "supersede"},
    )
    assert audit.status_code == 200
    assert any(item["target_id"] == user_node_id for item in audit.json()["items"])

    # 5) superseded 节点不进入默认上下文检索（freshness=active 过滤）
    search = _call(
        client,
        settings,
        "POST",
        f"{BASE}/search",
        pm,
        payload={
            "project_id": str(project_id),
            "query": "人工术语",
            "freshness": "active",
            "confidence_min": 0.6,
        },
    )
    assert search.status_code == 200, search.text
    assert all(item["node_id"] != user_node_id for item in search.json()["fused"])


def test_cross_agent_submit_approve_retrieve_closed_loop(client, settings, project_id):
    """Agent A（分析会话）提交候选 → 人工审批 → Agent B（MCP）检索闭环。"""
    pm = _principal(project_id)
    agent_a = PrincipalContext(
        actor_id="session-agent-a",
        role="service",
        project_scope=frozenset({project_id}),
        caller_service="cognitive-rt",
        request_id="req-agent-a",
    )
    op_id = f"analysis:session-a:{uuid.uuid4()}"
    submit = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        agent_a,
        payload={
            "project_id": str(project_id),
            "batch_type": "submit_knowledge",
            "operation_id": op_id,
            "items": [
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": "Glossary",
                    "payload": {
                        "title": "会话令牌",
                        "content": "分析会话提炼的令牌术语定义",
                        "properties": {
                            "term": "会话令牌",
                            "definition": "分析会话提炼的令牌术语定义",
                        },
                        "tags": ["analysis"],
                        "source": {
                            "origin": "analysis",
                            "session_id": "session-a",
                            "evidence_id": "ev-a-1",
                        },
                    },
                }
            ],
        },
    )
    assert submit.status_code == 200, submit.text
    submit_data = submit.json()
    assert submit_data["status"] == "pending_review"
    assert submit_data["decision"] is None

    # 未审批前 Agent B 检索不到
    agent_b = PrincipalContext(
        actor_id="mcp-key-agent-b",
        role="dev",
        project_scope=frozenset({project_id}),
        caller_service="integration-service",
        key_id="key-agent-b",
        request_id="req-agent-b",
    )
    before = _call(
        client,
        settings,
        "POST",
        f"{BASE}/search",
        agent_b,
        payload={"project_id": str(project_id), "query": "会话令牌", "top_k": 5},
    )
    assert before.status_code == 200, before.text
    assert all(item["title"] != "会话令牌" for item in before.json()["fused"])

    # 审批通过
    approved = _approve(client, settings, pm, submit_data["batch_id"])
    assert approved.status_code == 200, approved.text
    node_id = approved.json()["created"][0]["node_id"]

    # Agent B（另一个 MCP 身份）可检索到已审批知识
    after = _call(
        client,
        settings,
        "POST",
        f"{BASE}/search",
        agent_b,
        payload={
            "project_id": str(project_id),
            "query": "会话令牌",
            "top_k": 5,
            "freshness": "active",
            "confidence_min": 0.6,
        },
    )
    assert after.status_code == 200, after.text
    hits = {item["node_id"] for item in after.json()["fused"]}
    assert node_id in hits

    node = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", agent_b).json()
    assert node["source"]["origin"] == "analysis"
    assert node["source"]["evidence_id"] == "ev-a-1"
    assert node["confidence_score"] == 0.7


def test_lax_mode_project_policy_and_analysis_guard(client, settings, project_id, monkeypatch):
    from reqradar.knowledge_svc.config import get_settings

    def _lax_principal(scope_project, *, role="pm", lax=True, caller="api-service"):
        return PrincipalContext(
            actor_id="lax-user",
            role=role,
            project_scope=frozenset({scope_project}),
            lax_mode=lax,
            caller_service=caller,
        )

    def _submit(scope_project, *, source=None, title="自动入库术语", caller="api-service"):
        return _call(
            client,
            settings,
            "POST",
            f"{BASE}/submit",
            _lax_principal(scope_project, caller=caller),
            payload={
                "project_id": str(scope_project),
                "batch_type": "submit_knowledge",
                "operation_id": f"op-{uuid.uuid4()}",
                "items": [
                    {
                        "item_type": "node",
                        "action": "create",
                        "entity_type": "Glossary",
                        "payload": {
                            "title": title,
                            "content": f"{title} 定义 {uuid.uuid4()}",
                            "properties": {
                                "term": title,
                                "definition": f"{title} 定义",
                            },
                            "source": source or {},
                        },
                    }
                ],
            },
        )

    # 默认 LAX_MODE_ENABLED=false：即使提交方 lax_mode=True 也进入待审
    get_settings.cache_clear()
    default_resp = _submit(project_id, title="默认严格术语")
    assert default_resp.status_code == 200, default_resp.text
    assert default_resp.json()["status"] == "pending_review"

    # 开启全局 lax + 项目 allowlist：高可信来源自动通过，analysis 来源仍强制待审
    monkeypatch.setenv("LAX_MODE_ENABLED", "true")
    monkeypatch.setenv("LAX_PROJECT_ALLOWLIST", json.dumps([str(project_id)]))
    get_settings.cache_clear()
    try:
        auto = _submit(project_id, title="高可信自动术语")
        assert auto.status_code == 200, auto.text
        auto_data = auto.json()
        assert auto_data["status"] == "approved"
        assert auto_data["decision"] == "auto_approved"

        analysis = _submit(
            project_id,
            source={
                "origin": "analysis",
                "session_id": "s-analysis",
                "evidence_id": "ev-1",
            },
            title="分析来源术语",
            caller="cognitive-rt",
        )
        assert analysis.status_code == 200, analysis.text
        assert analysis.json()["status"] == "pending_review"
        assert analysis.json()["decision"] is None

        other_project = uuid.uuid4()
        not_allowed = _submit(other_project, title="非白名单项目术语")
        assert not_allowed.status_code == 200, not_allowed.text
        assert not_allowed.json()["status"] == "pending_review"
    finally:
        monkeypatch.delenv("LAX_MODE_ENABLED", raising=False)
        monkeypatch.delenv("LAX_PROJECT_ALLOWLIST", raising=False)
        get_settings.cache_clear()


def test_pending_conflict_snapshot_auto_process_and_batch_review(client, settings, project_id):
    pm = _principal(project_id)

    # 1) 先审批一个术语节点
    first = _submit_with_source(client, settings, pm, project_id, source={}, title="冲突术语")
    assert first.status_code == 200, first.text
    approved = _approve(client, settings, pm, first.json()["batch_id"])
    assert approved.status_code == 200, approved.text
    existing_node_id = approved.json()["created"][0]["node_id"]

    # 2) 提交同 key 标识候选：待审队列应标记同名已入库/重复
    second = _submit_with_source(client, settings, pm, project_id, source={}, title="冲突术语")
    assert second.status_code == 200, second.text
    second_batch = second.json()["batch_id"]
    pending = _call(
        client,
        settings,
        "GET",
        f"{BASE}/pending",
        pm,
        params={"project_id": str(project_id)},
    )
    assert pending.status_code == 200, pending.text
    pending_data = pending.json()
    entry = next(b for b in pending_data["batches"] if b["batch_id"] == second_batch)
    assert entry["duplicates"]["same_title_approved"] is True
    assert "summary" in pending_data and pending_data["summary"]["pending_total"] >= 1

    # 3) 自动判定：命中冲突 → needs_human_review 且不写入新节点
    auto = _call(
        client,
        settings,
        "POST",
        f"{BASE}/batches/{second_batch}/auto-process",
        pm,
    )
    assert auto.status_code == 200, auto.text
    auto_data = auto.json()
    assert auto_data["decision"] == "needs_human_review"
    assert auto_data["conflict_hint"]["has_conflict"] is True
    assert auto_data["status"] == "pending_review"

    batch_detail = _call(client, settings, "GET", f"{BASE}/batches/{second_batch}", pm)
    assert batch_detail.status_code == 200, batch_detail.text
    detail = batch_detail.json()
    assert detail["conflict_hint"]["has_conflict"] is True
    assert detail["conflict_hint"]["details"]

    # 4) 拒绝批次：必须填写原因并写审计
    rejected = _call(
        client,
        settings,
        "POST",
        f"{BASE}/batches/{second_batch}/reject",
        pm,
        payload={"review_comment": "与已有节点重复"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    audit = _call(
        client,
        settings,
        "GET",
        f"{BASE}/audit",
        pm,
        params={"project_id": str(project_id), "action": "reject"},
    )
    assert audit.status_code == 200
    assert any(item["target_id"] == second_batch for item in audit.json()["items"])

    # 5) 批量 review：两个新候选通过 batches/process 批量通过
    batch_ids = []
    for idx in range(2):
        resp = _submit_with_source(
            client,
            settings,
            pm,
            project_id,
            source={},
            title=f"批量审批术语{idx}-{uuid.uuid4().hex[:6]}",
        )
        assert resp.status_code == 200, resp.text
        batch_ids.append(resp.json()["batch_id"])
    processed = _call(
        client,
        settings,
        "POST",
        f"{BASE}/batches/process",
        pm,
        payload={"action": "approve", "batch_ids": batch_ids},
    )
    assert processed.status_code == 200, processed.text
    processed_data = processed.json()
    assert processed_data["processed"] == 2
    assert all(item["status"] == "approved" for item in processed_data["items"])

    # 已存在节点未被自动废弃
    existing = _call(client, settings, "GET", f"{BASE}/nodes/{existing_node_id}", pm).json()
    assert existing["status"] == "approved"
    assert existing["freshness"] == "active"


def test_auto_process_rejects_analysis_origin_candidate(client, settings, project_id):
    """分析来源候选即使人工触发自动判定也必须保持待审（严格审批策略）。"""
    pm = _principal(project_id)
    analysis_agent = PrincipalContext(
        actor_id="system:analysis-guard",
        role="service",
        project_scope=frozenset({project_id}),
        caller_service="cognitive-rt",
    )
    submitted = _submit_with_source(
        client,
        settings,
        analysis_agent,
        project_id,
        source={"origin": "analysis", "evidence_id": "ev-analysis-guard"},
        title="分析来源不可自动通过",
    )
    assert submitted.status_code == 200, submitted.text
    batch_id = submitted.json()["batch_id"]

    auto = _call(
        client,
        settings,
        "POST",
        f"{BASE}/batches/{batch_id}/auto-process",
        pm,
    )
    assert auto.status_code == 409, auto.text
    assert auto.json()["error"]["code"] == "CONFLICT"

    detail = _call(client, settings, "GET", f"{BASE}/batches/{batch_id}", pm)
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "pending_review"

    # 人工审批仍可正常通过
    approved = _approve(client, settings, pm, batch_id, comment="manual review ok")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"


def test_project_archive_soft_deletes_knowledge_and_audits(client, settings, project_id):
    pm = _principal(project_id)
    submitted = _submit_with_source(client, settings, pm, project_id, source={}, title="待归档术语")
    node_id = _approve(client, settings, pm, submitted.json()["batch_id"]).json()["created"][0][
        "node_id"
    ]

    # dev 无管理权限
    dev = _principal(project_id, role="dev")
    denied = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/archive",
        dev,
    )
    assert denied.status_code == 403

    archived = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/archive",
        pm,
        params={"reason": "project_deleted"},
    )
    assert archived.status_code == 200, archived.text
    data = archived.json()
    assert data["archived"] >= 1
    assert node_id in data["node_ids"]

    node = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm).json()
    assert node["status"] == "archived"
    assert node["is_deleted"] is True

    # 默认检索不再返回
    search = _call(
        client,
        settings,
        "POST",
        f"{BASE}/search",
        pm,
        payload={"project_id": str(project_id), "query": "待归档术语"},
    )
    assert all(item["node_id"] != node_id for item in search.json()["fused"])

    audit = _call(
        client,
        settings,
        "GET",
        f"{BASE}/audit",
        pm,
        params={"project_id": str(project_id), "action": "archive_project"},
    )
    assert audit.status_code == 200
    assert any(item["target_type"] == "project" for item in audit.json()["items"])


def test_cross_project_same_operation_id_isolated(client, settings, project_id):
    """AUDIT-004：幂等键包含 project_id，不同项目相同 operation_id 互不影响。"""
    other_project = uuid.uuid4()
    pm_a = _principal(project_id)
    pm_b = _principal(other_project)
    op_id = f"same-op-{uuid.uuid4()}"
    resp_a = _submit_node(
        client,
        settings,
        pm_a,
        project_id,
        entity_type="Glossary",
        title=f"项目A术语-{uuid.uuid4().hex[:6]}",
        content="项目 A 内容",
        properties={"term": "A", "definition": "项目 A 内容"},
        operation_id=op_id,
    )
    assert resp_a.status_code == 200, resp_a.text
    resp_b = _submit_node(
        client,
        settings,
        pm_b,
        other_project,
        entity_type="Glossary",
        title=f"项目B术语-{uuid.uuid4().hex[:6]}",
        content="项目 B 内容",
        properties={"term": "B", "definition": "项目 B 内容"},
        operation_id=op_id,
    )
    assert resp_b.status_code == 200, resp_b.text
    a, b = resp_a.json(), resp_b.json()
    assert a["batch_id"] != b["batch_id"]
    assert a["project_id"] == str(project_id)
    assert b["project_id"] == str(other_project)
    assert a["items"][0]["payload"]["title"].startswith("项目A")
    assert b["items"][0]["payload"]["title"].startswith("项目B")


def test_reindex_rejects_cross_project_node_ids(client, settings, project_id):
    """AUDIT-016：项目 A 管理 Principal 不能重嵌项目 B 节点。"""
    other_project = uuid.uuid4()
    pm_a = _principal(project_id)
    pm_b = _principal(other_project)
    resp = _submit_node(
        client,
        settings,
        pm_b,
        other_project,
        entity_type="Glossary",
        title=f"跨项目重嵌-{uuid.uuid4().hex[:6]}",
        content="跨项目内容",
        properties={"term": "跨项目", "definition": "跨项目内容"},
    )
    assert resp.status_code == 200, resp.text
    approved = _approve(client, settings, pm_b, resp.json()["batch_id"])
    other_node = approved.json()["created"][0]["node_id"]
    denied = _call(
        client,
        settings,
        "POST",
        f"{BASE}/reindex",
        pm_a,
        payload={"project_id": str(project_id), "node_ids": [other_node]},
    )
    assert denied.status_code == 404, denied.text


def test_legacy_node_type_alias_is_canonicalized(client, settings, project_id):
    """AUDIT-011：旧别名 glossary 提交后按 canonical 类型 Glossary 落库/返回。"""
    pm = _principal(project_id)
    resp = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="glossary",
        title=f"别名术语-{uuid.uuid4().hex[:6]}",
        content="别名术语定义",
        properties={"term": "别名", "definition": "别名术语定义"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["items"][0]["entity_type"] == "Glossary"
    approved = _approve(client, settings, pm, resp.json()["batch_id"])
    assert approved.status_code == 200, approved.text
    node_id = approved.json()["created"][0]["node_id"]
    node = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm).json()
    assert node["type"] == "Glossary"


def test_reconcile_missing_embeddings_recovers_vector(
    client, settings, project_id, session_factory, fake_embedding
):
    """AUDIT-005：审批后缺失向量的节点可由启动/周期对账自动补向量。"""
    import asyncio

    from sqlalchemy import delete

    from reqradar.knowledge_svc.indexing.background_tasks import (
        ACTIVE_TASKS,
        reconcile_missing_embeddings,
    )
    from reqradar.knowledge_svc.knowledge.models import NodeEmbedding

    pm = _principal(project_id)
    resp = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="Glossary",
        title=f"补向量恢复-{uuid.uuid4().hex[:6]}",
        content="补向量恢复内容",
        properties={"term": "恢复", "definition": "补向量恢复内容"},
    )
    assert resp.status_code == 200, resp.text
    node_id = _approve(client, settings, pm, resp.json()["batch_id"]).json()["created"][0][
        "node_id"
    ]
    assert _wait_vector_ready(client, settings, pm, node_id)["vector_ready"] is True

    async def _drop_and_reconcile():
        async with session_factory() as session:
            await session.execute(
                delete(NodeEmbedding).where(NodeEmbedding.node_id == uuid.UUID(node_id))
            )
            await session.commit()
        queued = await reconcile_missing_embeddings(
            session_factory=session_factory, embedding_client=fake_embedding
        )
        assert queued >= 1
        tasks = list(ACTIVE_TASKS)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(_drop_and_reconcile())
    assert _wait_vector_ready(client, settings, pm, node_id)["vector_ready"] is True


def test_project_archive_cancels_pending_batches(client, settings, project_id):
    """AUDIT-022：项目归档时同步取消该项目 pending 审批批次。"""
    pm = _principal(project_id)
    pending = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="Glossary",
        title=f"待审批取消-{uuid.uuid4().hex[:6]}",
        content="待审批取消内容",
        properties={"term": "取消", "definition": "待审批取消内容"},
    )
    assert pending.status_code == 200, pending.text
    batch_id = pending.json()["batch_id"]
    archived = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/archive",
        pm,
        params={"reason": "project_deleted"},
    )
    assert archived.status_code == 200, archived.text
    data = archived.json()
    assert data["cancelled_batches"] >= 1
    assert batch_id in data["cancelled_batch_ids"]
    detail = _call(client, settings, "GET", f"{BASE}/batches/{batch_id}", pm)
    assert detail.status_code == 200
    assert detail.json()["status"] == "rejected"


def test_profile_rebuild_update_reuses_node_and_protects_human_verified(
    client, settings, project_id, session_factory, monkeypatch
):
    """T0.3：profile_rebuild 更新复用同一节点、origin=scan、人工确认节点强制人工审批。"""
    from sqlalchemy import func, select

    from reqradar.knowledge_svc.config import get_settings
    from reqradar.knowledge_svc.knowledge.models import KnowledgeNode

    monkeypatch.setenv("LAX_MODE_ENABLED", "true")
    get_settings.cache_clear()
    try:
        pm = _principal(project_id, lax_mode=True)
        title = "项目知识画像: RebuildTest"
        base_props = {
            "name": "RebuildTest",
            "description": "初始描述",
            "tech_stack": ["python"],
            "architecture": "modular",
        }

        def _submit(action, description, *, node_id=None, base_version=None, op=None):
            payload = {
                "title": title,
                "content": description,
                "properties": {**base_props, "description": description},
                "tags": ["project_profile", "rebuild"],
                "source": {"source_ref": "profile:rebuild"},
            }
            if action == "update":
                payload["node_id"] = node_id
                payload["base_version"] = base_version
            return _call(
                client,
                settings,
                "POST",
                f"{BASE}/submit",
                pm,
                payload={
                    "project_id": str(project_id),
                    "batch_type": "profile_rebuild",
                    "operation_id": op or f"pr-{uuid.uuid4()}",
                    "items": [
                        {
                            "item_type": "node",
                            "action": action,
                            "entity_type": "ProjectProfile",
                            "payload": payload,
                        }
                    ],
                },
            )

        created = _submit("create", "初始描述")
        assert created.status_code == 200, created.text
        created_data = created.json()
        assert created_data["status"] == "pending_review"
        approved = _approve(client, settings, pm, created_data["batch_id"])
        assert approved.status_code == 200, approved.text
        node_id = approved.json()["created"][0]["node_id"]

        got = _call(
            client, settings, "GET", f"{BASE}/profile", pm, params={"project_id": str(project_id)}
        )
        profile = got.json()["profile"]
        assert profile["node_id"] == node_id
        assert profile["source"]["origin"] == "scan"
        assert profile["quality"]["human_verified"] is False
        assert profile["confidence_score"] == 0.6
        assert profile["version"] == 1

        # 非人工确认节点：profile_rebuild 更新在 lax 模式无冲突自动通过
        updated = _submit(
            "update", "更新描述1", node_id=node_id, base_version=profile["version"]
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["status"] == "approved"
        assert updated.json()["decision"] == "auto_approved"

        # 人工验证后：扫描重建更新必须进入待审，不能自动覆盖
        verified = _call(
            client, settings, "POST", f"{BASE}/nodes/{node_id}/verify", pm, payload={}
        )
        assert verified.status_code == 200, verified.text
        assert verified.json()["version"] == 3
        assert verified.json()["quality"]["human_verified"] is True

        protected = _submit("update", "更新描述2", node_id=node_id, base_version=3)
        assert protected.status_code == 200, protected.text
        assert protected.json()["status"] == "pending_review"
        assert protected.json()["decision"] is None
        got_protected = _call(
            client, settings, "GET", f"{BASE}/profile", pm, params={"project_id": str(project_id)}
        )
        assert got_protected.json()["profile"]["properties"]["description"] == "更新描述1"
        assert got_protected.json()["profile"]["version"] == 3

        # 过期的 base_version 审批时返回版本冲突（409）
        stale = _submit("update", "过期基线描述", node_id=node_id, base_version=1)
        assert stale.status_code == 200, stale.text
        conflict = _approve(client, settings, pm, stale.json()["batch_id"])
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["error"]["code"] == "CONFLICT"

        # 全项目只存在一个 ProjectProfile 节点
        import asyncio

        async def _count_profiles():
            async with session_factory() as s:
                return (
                    await s.execute(
                        select(func.count())
                        .select_from(KnowledgeNode)
                        .where(
                            KnowledgeNode.project_id == project_id,
                            KnowledgeNode.type == "ProjectProfile",
                            KnowledgeNode.is_deleted.is_(False),
                        )
                    )
                ).scalar_one()

        assert asyncio.run(_count_profiles()) == 1
    finally:
        monkeypatch.delenv("LAX_MODE_ENABLED", raising=False)
        get_settings.cache_clear()


def test_source_evidence_snapshot_persists_with_node(client, settings, project_id):
    """T0.5：提交带 source.evidence 的节点后，长期证据摘要保留且不依赖会话表。"""
    pm = _principal(project_id)
    op_id = f"op-evidence-{uuid.uuid4()}"
    evidence = [
        {
            "evidence_id": "ev-001",
            "kind": "session_evidence",
            "type": "code",
            "source_uri": "src/auth.py",
            "source_display_name": "auth.py",
            "excerpt": "长内容" * 600,
            "observed_at": "2026-12-23T00:00:00+00:00",
            "session_id": "session-deleted-later",
            "confidence": 0.8,
            "unexpected": "dropped",
        },
        {"evidence_id": "", "excerpt": ""},
        "invalid",
    ]
    resp = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "submit_knowledge",
            "operation_id": op_id,
            "items": [
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": "Glossary",
                    "payload": {
                        "title": f"证据术语-{uuid.uuid4().hex[:6]}",
                        "content": "定义",
                        "properties": {"term": "证据术语", "definition": "定义"},
                        "tags": ["evidence"],
                        "source": {
                            "origin": "analysis",
                            "evidence_id": "ev-001",
                            "source_ref": "evidence:ev-001",
                            "evidence": evidence,
                        },
                    },
                }
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    approved = _approve(client, settings, pm, resp.json()["batch_id"])
    assert approved.status_code == 200, approved.text
    node_id = approved.json()["created"][0]["node_id"]
    detail = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm)
    assert detail.status_code == 200, detail.text
    source = detail.json()["source"]
    assert source["evidence_id"] == "ev-001"
    assert source["source_ref"] == "evidence:ev-001"
    assert len(source["evidence"]) == 1
    entry = source["evidence"][0]
    assert entry["evidence_id"] == "ev-001"
    assert entry["session_id"] == "session-deleted-later"
    assert len(entry["excerpt"]) == 500
    assert "unexpected" not in entry
    original_origin = source.get("origin")

    update = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "submit_knowledge",
            "operation_id": f"op-evidence-update-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "node",
                    "action": "update",
                    "entity_type": "Glossary",
                    "payload": {
                        "node_id": node_id,
                        "title": detail.json()["title"],
                        "content": "更新后的定义",
                        "properties": {"term": "证据术语", "definition": "更新后的定义"},
                    },
                }
            ],
        },
    )
    assert update.status_code == 200, update.text
    approved_update = _approve(client, settings, pm, update.json()["batch_id"])
    assert approved_update.status_code == 200, approved_update.text
    updated_detail = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm).json()
    updated_source = updated_detail["source"]
    assert updated_source["evidence_id"] == "ev-001"
    assert updated_source["source_ref"] == "evidence:ev-001"
    assert len(updated_source["evidence"]) == 1
    assert updated_source["origin"] == original_origin


def test_code_ref_validation_and_persistence(client, settings, project_id):
    """T1.2：非法 code_ref 返回 400；合法 source.code_ref/code_refs 入库且可读。"""
    pm = _principal(project_id)
    invalid = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "submit_knowledge",
            "operation_id": f"op-bad-ref-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": "CodeSnippet",
                    "payload": {
                        "title": "坏引用",
                        "content": "invalid",
                        "properties": {
                            "name": "bad_fn",
                            "type": "function",
                            "responsibility": "bad",
                            "file_path": "src/a.py",
                        },
                        "tags": ["code"],
                        "source": {
                            "code_ref": {
                                "source_id": "repo:p",
                                "file_path": "a.py",
                                "symbol_kind": "unknown",
                            }
                        },
                    },
                }
            ],
        },
    )
    assert invalid.status_code == 400, invalid.text
    assert invalid.json()["error"]["code"] == "INVALID_INPUT"

    code_ref = {
        "source_id": f"repo:{project_id}",
        "repo_revision": "abc123",
        "file_path": "./src/a.py",
        "qualified_name": "verify_token",
        "symbol_kind": "function",
        "line_start": 10,
        "line_end": 20,
    }
    valid = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "submit_knowledge",
            "operation_id": f"op-good-ref-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": "CodeSnippet",
                    "payload": {
                        "title": "令牌校验",
                        "content": "校验令牌",
                        "properties": {
                            "name": "verify_token",
                            "type": "function",
                            "responsibility": "校验令牌",
                            "file_path": "src/a.py",
                        },
                        "tags": ["code"],
                        "source": {
                            "origin": "user",
                            "code_ref": code_ref,
                            "code_refs": [
                                code_ref,
                                dict(code_ref, file_path="src/b.py", line_start=30, line_end=40),
                            ],
                        },
                    },
                }
            ],
        },
    )
    assert valid.status_code == 200, valid.text
    approved = _approve(client, settings, pm, valid.json()["batch_id"])
    assert approved.status_code == 200, approved.text
    node_id = approved.json()["created"][0]["node_id"]
    detail = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm)
    assert detail.status_code == 200, detail.text
    source = detail.json()["source"]
    assert source["code_ref"]["file_path"] == "src/a.py"
    assert source["code_ref"]["symbol_kind"] == "function"
    assert len(source["code_refs"]) == 2
    assert source["code_refs"][0]["line_start"] == 10


def test_update_source_merges_evidence_and_ignores_spoofed_metadata(
    client, settings, project_id
):
    pm = _principal(project_id)
    code_ref = {
        "source_id": f"repo:{project_id}",
        "repo_revision": "abc123",
        "file_path": "billing/limit.py",
        "qualified_name": "LimitPriceService.calc",
        "symbol_kind": "function",
        "line_start": 10,
        "line_end": 20,
    }
    doc_ref = {
        "raw_context_id": str(uuid.uuid4()),
        "content_hash": "hash-limit",
        "section_path": "2.1 限价规则",
    }
    evidence = [
        {
            "evidence_id": "ev-1",
            "kind": "session_evidence",
            "source_uri": "billing/limit.py",
            "excerpt": "限价规则证据",
        }
    ]
    submitted = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="CodeSnippet",
        title="限价计算",
        content="限价规则计算实现",
        properties={
            "name": "calc",
            "type": "function",
            "responsibility": "计算限价",
            "file_path": "billing/limit.py",
        },
        source={"code_ref": code_ref, "doc_refs": [doc_ref], "evidence": evidence},
    )
    assert submitted.status_code == 200, submitted.text
    approved = _approve(client, settings, pm, submitted.json()["batch_id"])
    assert approved.status_code == 200, approved.text
    node_id = approved.json()["created"][0]["node_id"]
    detail = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm).json()
    assert detail["source"]["code_ref"]["file_path"] == "billing/limit.py"
    assert detail["source"]["doc_refs"][0]["content_hash"] == "hash-limit"
    assert detail["source"]["evidence"][0]["evidence_id"] == "ev-1"
    original_created_by = detail["source"].get("created_by")

    update = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "submit_knowledge",
            "operation_id": f"op-update-spoof-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "node",
                    "action": "update",
                    "entity_type": "CodeSnippet",
                    "payload": {
                        "node_id": node_id,
                        "base_version": detail["version"],
                        "properties": {
                            "name": "calc",
                            "type": "function",
                            "responsibility": "计算限价（更新）",
                            "file_path": "billing/limit.py",
                        },
                        "source": {
                            "origin": "admin",
                            "agent_key_id": "forged-key",
                            "created_by": "forged-user",
                            "project_id": str(uuid.uuid4()),
                            "evidence": [
                                {
                                    "evidence_id": "ev-2",
                                    "kind": "recommendation",
                                    "source_uri": "tests/test_limit.py",
                                    "excerpt": "回归证据",
                                }
                            ],
                        },
                    },
                }
            ],
        },
    )
    assert update.status_code == 200, update.text
    approved_update = _approve(client, settings, pm, update.json()["batch_id"])
    assert approved_update.status_code == 200, approved_update.text
    updated = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm).json()
    source = updated["source"]
    # 可信来源字段不可被 update payload 伪造；既有来源继续保留
    assert source["origin"] == detail["source"]["origin"]
    assert source["created_by"] == original_created_by
    assert source["project_id"] == str(project_id)
    assert source.get("agent_key_id") != "forged-key"
    # 已有 code_ref 保留，新证据合并写入
    assert source["code_ref"]["file_path"] == "billing/limit.py"
    assert source["evidence"][0]["evidence_id"] == "ev-2"


def test_freshness_reconcile_marks_stale_and_records_revision(
    client, settings, project_id
):
    """T1.6：数据源 revision 变化 -> 节点 stale + revision + 审计；dry_run/重复不变。"""
    pm = _principal(project_id)
    source_id = f"repo:{project_id}"
    old_rev = "rev-old"
    new_rev = "rev-new"

    def _submit_code(op):
        return _call(
            client,
            settings,
            "POST",
            f"{BASE}/submit",
            pm,
            payload={
                "project_id": str(project_id),
                "batch_type": "submit_knowledge",
                "operation_id": op,
                "items": [
                    {
                        "item_type": "node",
                        "action": "create",
                        "entity_type": "CodeSnippet",
                        "payload": {
                            "title": "版本绑定代码",
                            "content": "代码内容",
                            "properties": {
                                "name": "verify",
                                "type": "function",
                                "responsibility": "校验",
                                "file_path": "src/a.py",
                            },
                            "tags": ["code"],
                            "source": {
                                "origin": "user",
                                "code_refs": [
                                    {
                                        "source_id": source_id,
                                        "repo_revision": old_rev,
                                        "file_path": "src/a.py",
                                        "symbol_kind": "file",
                                    }
                                ],
                            },
                        },
                    }
                ],
            },
        )

    submitted = _submit_code(f"op-rev-{uuid.uuid4()}")
    assert submitted.status_code == 200, submitted.text
    approved = _approve(client, settings, pm, submitted.json()["batch_id"])
    assert approved.status_code == 200, approved.text
    node_id = approved.json()["created"][0]["node_id"]

    dry = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/freshness/reconcile",
        pm,
        payload={
            "source_revisions": {source_id: new_rev},
            "dry_run": True,
        },
    )
    assert dry.status_code == 200, dry.text
    assert dry.json()["marked"] == 1
    assert dry.json()["dry_run"] is True
    unchanged = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm).json()
    assert unchanged["freshness"] == "active"
    assert unchanged["version"] == 1

    applied = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/freshness/reconcile",
        pm,
        payload={
            "source_revisions": {source_id: new_rev},
            "dry_run": False,
        },
    )
    assert applied.status_code == 200, applied.text
    applied_data = applied.json()
    assert applied_data["marked"] == 1
    assert node_id in applied_data["node_ids"]
    detail = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm).json()
    assert detail["freshness"] == "stale"
    assert detail["status"] == "approved"
    assert detail["version"] == 2
    assert detail["confidence_score"] == unchanged["confidence_score"]
    assert detail["quality"] == unchanged["quality"]

    revs = _call(
        client,
        settings,
        "GET",
        f"{BASE}/nodes/{node_id}/revisions",
        pm,
    ).json()
    assert revs["items"][0]["version"] == 2
    assert revs["items"][0]["action"] == "mark_stale_source"

    audit = _call(
        client,
        settings,
        "GET",
        f"{BASE}/audit",
        pm,
        params={
            "project_id": str(project_id),
            "target_type": "node",
            "target_id": node_id,
            "action": "mark_stale",
        },
    )
    assert audit.status_code == 200, audit.text
    audit_items = audit.json()["items"]
    assert audit_items
    assert audit_items[0]["detail"]["reason"] == "source_revision_changed"
    assert audit_items[0]["detail"]["source_id"] == source_id
    assert audit_items[0]["detail"]["recorded_revision"] == old_rev
    assert audit_items[0]["detail"]["current_revision"] == new_rev

    # 已 stale 节点不再重复处理
    again = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/freshness/reconcile",
        pm,
        payload={"source_revisions": {source_id: new_rev}},
    )
    assert again.status_code == 200, again.text
    assert again.json()["marked"] == 0
