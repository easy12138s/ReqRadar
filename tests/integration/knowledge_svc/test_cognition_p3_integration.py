"""T3.3/T3.4 P3 集成：认知水位、差异查询、文档 revision reconcile。"""

from __future__ import annotations

import json
import urllib.parse
import uuid

from reqradar.knowledge_svc.application.internal_auth import build_signed_headers
from reqradar.knowledge_svc.application.principal import PrincipalContext

BASE = "/internal/v2/knowledge"


def _principal(project_id: uuid.UUID, role: str = "pm") -> PrincipalContext:
    return PrincipalContext(
        actor_id="user-1",
        role=role,
        project_scope=frozenset({project_id}),
        caller_service="api-service",
    )


def _call(client, settings, method, path, principal, *, payload=None, params=None):
    service_id = principal.caller_service or "api-service"
    credential = {
        "api-service": "api-secret",
        "cognitive-rt": "cognitive-secret",
        "integration-service": "integration-secret",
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


def _approve(client, settings, pm, batch_id):
    resp = _call(
        client,
        settings,
        "POST",
        f"{BASE}/batches/{batch_id}/approve",
        pm,
        payload={"review_comment": "ok"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _submit_glossary(client, settings, pm, project_id, *, title, content, source=None, action="create", node_id=None, base_version=None):
    item_payload = {
        "title": title,
        "content": content,
        "properties": {"term": title, "definition": content},
        "tags": ["p3"],
        "source": source or {"origin": "user"},
    }
    if action == "update":
        item_payload["node_id"] = node_id
        item_payload["base_version"] = base_version
    resp = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "submit_knowledge",
            "operation_id": f"p3-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "node",
                    "action": action,
                    "entity_type": "Glossary",
                    "payload": item_payload,
                }
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_watermark_create_list_diff_and_profile_trigger(client, settings, project_id):
    pm = _principal(project_id)
    first = _submit_glossary(
        client, settings, pm, project_id, title="P3 术语一", content="初始"
    )
    first_created = _approve(client, settings, pm, first["batch_id"])
    node1 = first_created["created"][0]["node_id"]

    wm1_resp = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/watermarks",
        pm,
        payload={"label": "基线", "source_revisions": {f"repo:{project_id}": "rev-1"}},
    )
    assert wm1_resp.status_code == 200, wm1_resp.text
    wm1 = wm1_resp.json()
    assert wm1["revision_seq"] >= 1
    assert wm1["label"] == "基线"
    assert wm1["created_by"] == "user-1"

    # 更新已有节点 + 新增节点
    upd = _submit_glossary(
        client,
        settings,
        pm,
        project_id,
        title="P3 术语一",
        content="更新后",
        action="update",
        node_id=node1,
        base_version=1,
    )
    _approve(client, settings, pm, upd["batch_id"])
    second = _submit_glossary(
        client, settings, pm, project_id, title="P3 术语二", content="新增"
    )
    second_created = _approve(client, settings, pm, second["batch_id"])
    node2 = second_created["created"][0]["node_id"]

    wm2_resp = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/watermarks",
        pm,
        payload={"label": "发布前"},
    )
    assert wm2_resp.status_code == 200, wm2_resp.text
    wm2 = wm2_resp.json()
    assert wm2["revision_seq"] > wm1["revision_seq"]

    listed = _call(
        client, settings, "GET", f"{BASE}/projects/{project_id}/watermarks", pm
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] >= 2

    diff = _call(
        client,
        settings,
        "GET",
        f"{BASE}/projects/{project_id}/changes",
        pm,
        params={"from": wm1["id"], "to": wm2["id"]},
    )
    assert diff.status_code == 200, diff.text
    data = diff.json()
    assert any(item["node_id"] == node2 for item in data["added"])
    assert any(item["node_id"] == node1 for item in data["updated"])
    assert data["summary"]["total"] >= 2
    assert data["from"]["revision_seq"] == wm1["revision_seq"]
    assert data["to"]["revision_seq"] == wm2["revision_seq"]

    # latest 对比
    diff_latest = _call(
        client,
        settings,
        "GET",
        f"{BASE}/projects/{project_id}/changes",
        pm,
        params={"from": wm1["id"], "to": "latest"},
    )
    assert diff_latest.status_code == 200, diff_latest.text
    assert diff_latest.json()["to"]["watermark_id"] == "latest"

    # ProjectProfile 审批通过自动创建水位
    profile_resp = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "profile_rebuild",
            "operation_id": f"p3-profile-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": "ProjectProfile",
                    "payload": {
                        "title": "项目知识画像: P3",
                        "content": "画像",
                        "properties": {
                            "name": "P3",
                            "description": "画像",
                            "tech_stack": ["python"],
                            "architecture": "modular",
                        },
                        "tags": ["project_profile"],
                        "source": {"source_ref": "profile:rebuild"},
                    },
                }
            ],
        },
    )
    assert profile_resp.status_code == 200, profile_resp.text
    _approve(client, settings, pm, profile_resp.json()["batch_id"])
    listed_after = _call(
        client, settings, "GET", f"{BASE}/projects/{project_id}/watermarks", pm
    ).json()
    assert any(item["label"] == "profile_approved" for item in listed_after["items"])

    # dev 无权创建水位
    dev = _principal(project_id, role="dev")
    forbidden = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/watermarks",
        dev,
        payload={"label": "dev"},
    )
    assert forbidden.status_code == 403, forbidden.text


def _submit_node(client, settings, pm, project_id, *, entity_type, title, content, properties, source=None, tags=None):
    resp = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "submit_knowledge",
            "operation_id": f"p3-node-{uuid.uuid4()}",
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
                        "source": source or {"origin": "user"},
                    },
                }
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_project_stats_exposes_exact_extended_metrics(client, settings, project_id):
    pm = _principal(project_id)
    # 业务模块 1：带 code_ref（稍后被 reconcile 标 stale）
    mod_code = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="ModuleProfile",
        title="auth",
        content="认证模块",
        properties={
            "module_name": "auth",
            "responsibility": "认证模块",
            "module_kind": "business",
        },
        source={
            "origin": "user",
            "code_ref": {
                "source_id": f"repo:{project_id}",
                "repo_revision": "rev-old",
                "file_path": "auth.py",
                "symbol_kind": "file",
            },
        },
    )
    _approve(client, settings, pm, mod_code["batch_id"])
    # 业务模块 2：无 code_ref
    mod_noref = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="ModuleProfile",
        title="billing",
        content="计费模块",
        properties={
            "module_name": "billing",
            "responsibility": "计费模块",
            "module_kind": "business",
        },
    )
    _approve(client, settings, pm, mod_noref["batch_id"])
    # 代码目录型模块不计入 business_count
    code_dir = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="ModuleProfile",
        title="src",
        content="代码目录",
        properties={
            "module_name": "src",
            "responsibility": "代码目录",
            "module_kind": "code_directory",
        },
    )
    _approve(client, settings, pm, code_dir["batch_id"])
    # Glossary 带 data tag -> data_integration_count
    glossary = _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="Glossary",
        title="数据术语",
        content="数据集成术语",
        properties={"term": "数据术语", "definition": "数据集成术语"},
        tags=["data"],
    )
    _approve(client, settings, pm, glossary["batch_id"])

    reconcile = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/freshness/reconcile",
        pm,
        payload={"source_revisions": {f"repo:{project_id}": "rev-new"}},
    )
    assert reconcile.status_code == 200, reconcile.text
    assert reconcile.json()["marked"] == 1

    # 留 1 个待审批批次
    _submit_node(
        client,
        settings,
        pm,
        project_id,
        entity_type="Glossary",
        title="待审术语",
        content="待审",
        properties={"term": "待审术语", "definition": "待审"},
    )

    stats_resp = _call(
        client,
        settings,
        "GET",
        f"{BASE}/stats",
        pm,
        params={"project_id": str(project_id)},
    )
    assert stats_resp.status_code == 200, stats_resp.text
    stats = stats_resp.json()
    assert stats["by_type"]["ModuleProfile"] == 3
    assert stats["stale_by_type"]["ModuleProfile"] == 1
    assert stats["module_stats"]["total"] == 3
    assert stats["module_stats"]["business_count"] == 2
    assert stats["module_stats"]["code_directory_count"] == 1
    assert stats["module_stats"]["business_without_code_ref"] == 1
    assert stats["module_stats"]["business_with_code_ref"] == 1
    assert stats["module_stats"]["business_stale_count"] == 1
    assert stats["data_integration_count"] == 1
    assert stats["pending_reviews"] == 1


def test_reconcile_cursor_scans_all_pages_with_limit_one(client, settings, project_id):
    pm = _principal(project_id)
    source = {
        "origin": "user",
        "code_ref": {
            "source_id": f"repo:{project_id}",
            "repo_revision": "rev-old",
            "file_path": "a.py",
            "symbol_kind": "file",
        },
    }
    node_ids = []
    for idx in range(3):
        submitted = _submit_glossary(
            client,
            settings,
            pm,
            project_id,
            title=f"分页术语 {idx}",
            content="分页",
            source=source,
        )
        approved = _approve(client, settings, pm, submitted["batch_id"])
        node_ids.append(approved["created"][0]["node_id"])

    reconcile = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/freshness/reconcile",
        pm,
        payload={
            "source_revisions": {f"repo:{project_id}": "rev-new"},
            "limit": 1,
        },
    )
    assert reconcile.status_code == 200, reconcile.text
    body = reconcile.json()
    assert body["marked"] == 3
    assert body["checked"] == 3
    assert body["has_more"] is False
    assert set(body["node_ids"]) == set(node_ids)
    for node_id in node_ids:
        detail = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm).json()
        assert detail["freshness"] == "stale"


def test_doc_ref_revision_reconcile_marks_stale(client, settings, project_id):
    pm = _principal(project_id)
    submitted = _submit_glossary(
        client,
        settings,
        pm,
        project_id,
        title="文档证据术语",
        content="文档引用",
        source={
            "origin": "user",
            "doc_refs": [
                {
                    "raw_context_id": "rc-1",
                    "content_hash": "hash-old",
                    "section_path": "2.1",
                }
            ],
        },
    )
    approved = _approve(client, settings, pm, submitted["batch_id"])
    node_id = approved["created"][0]["node_id"]

    reconcile = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/freshness/reconcile",
        pm,
        payload={"source_revisions": {"doc:rc-1": "hash-new"}},
    )
    assert reconcile.status_code == 200, reconcile.text
    assert reconcile.json()["marked"] == 1
    detail = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm).json()
    assert detail["freshness"] == "stale"
    assert detail["source"]["doc_refs"][0]["raw_context_id"] == "rc-1"
