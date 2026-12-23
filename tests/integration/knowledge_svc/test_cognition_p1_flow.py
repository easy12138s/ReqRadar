"""T1.7 P1 端到端场景：画像重建 → 模块 code_ref → 代码聚合 → revision reconcile → 历史。"""

from __future__ import annotations

import asyncio
import json
import urllib.parse
import uuid
from datetime import UTC, datetime

from sqlalchemy import create_engine as create_sync_engine
from sqlalchemy.orm import sessionmaker

from reqradar.knowledge_svc.application.internal_auth import build_signed_headers
from reqradar.knowledge_svc.application.principal import PrincipalContext

BASE = "/internal/v2/knowledge"


def _principal(project_id: uuid.UUID) -> PrincipalContext:
    return PrincipalContext(
        actor_id="user-1",
        role="pm",
        project_scope=frozenset({project_id}),
        caller_service="api-service",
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
):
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


def test_cognition_p1_flow_end_to_end(client, settings, project_id, tmp_path):
    pm = _principal(project_id)
    project_name = "P1 Flow Project"

    # 1) profile_rebuild: 首次 create + 审批，随后 update 不产生重复节点
    profile_props = {
        "name": project_name,
        "description": "初始画像",
        "tech_stack": ["python"],
        "architecture": "modular",
    }
    create_profile = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "profile_rebuild",
            "operation_id": f"p1-profile-create-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": "ProjectProfile",
                    "payload": {
                        "title": f"项目知识画像: {project_name}",
                        "content": "初始画像",
                        "properties": profile_props,
                        "tags": ["project_profile", "rebuild"],
                        "source": {
                            "source_ref": "profile:rebuild",
                            "generated_by": "repo_scan@2",
                            "repo_revision": "rev-old",
                        },
                    },
                }
            ],
        },
    )
    assert create_profile.status_code == 200, create_profile.text
    assert create_profile.json()["status"] == "pending_review"
    profile_created = _approve(client, settings, pm, create_profile.json()["batch_id"])
    profile_node_id = profile_created["created"][0]["node_id"]

    update_profile = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "profile_rebuild",
            "operation_id": f"p1-profile-update-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "node",
                    "action": "update",
                    "entity_type": "ProjectProfile",
                    "payload": {
                        "node_id": profile_node_id,
                        "base_version": 1,
                        "title": f"项目知识画像: {project_name}",
                        "content": "更新画像",
                        "properties": {**profile_props, "description": "更新画像"},
                        "tags": ["project_profile", "rebuild"],
                        "source": {
                            "source_ref": "profile:rebuild",
                            "generated_by": "repo_scan@2",
                            "repo_revision": "rev-old",
                        },
                    },
                }
            ],
        },
    )
    assert update_profile.status_code == 200, update_profile.text
    assert update_profile.json()["status"] == "pending_review"
    _approve(client, settings, pm, update_profile.json()["batch_id"])
    got_profile = _call(
        client,
        settings,
        "GET",
        f"{BASE}/profile",
        pm,
        params={"project_id": str(project_id)},
    ).json()["profile"]
    assert got_profile["node_id"] == profile_node_id
    assert got_profile["version"] == 2
    assert got_profile["source"]["origin"] == "scan"

    # 2) 提交带 code_refs 的业务 ModuleProfile
    module_props = {
        "module_name": "auth",
        "responsibility": "认证与授权",
        "module_kind": "business",
        "business_domain": "security",
        "related_requirements": ["REQ-001"],
    }
    module_source = {
        "origin": "user",
        "code_refs": [
            {
                "source_id": f"repo:{project_id}",
                "repo_revision": "rev-old",
                "file_path": "src/auth",
                "symbol_kind": "directory",
            }
        ],
    }
    create_module = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "submit_knowledge",
            "operation_id": f"p1-module-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": "ModuleProfile",
                    "payload": {
                        "title": "auth",
                        "content": "认证与授权",
                        "properties": module_props,
                        "tags": ["module", "business"],
                        "source": module_source,
                    },
                }
            ],
        },
    )
    assert create_module.status_code == 200, create_module.text
    module_created = _approve(client, settings, pm, create_module.json()["batch_id"])
    module_id = module_created["created"][0]["node_id"]
    module_node = _call(client, settings, "GET", f"{BASE}/nodes/{module_id}", pm).json()
    assert module_node["properties"]["related_requirements"] == ["REQ-001"]
    assert module_node["source"]["code_refs"][0]["file_path"] == "src/auth"

    # 3) 查询代码聚合（SQLite 主库 ORM）
    from reqradar.kernel.models import CodeDependency, CodeModule, Project
    from services.api import code_links

    db_path = tmp_path / "p1_flow.db"
    sync_engine = create_sync_engine(f"sqlite:///{db_path}")
    import reqradar.kernel.models  # noqa: F401
    from reqradar.kernel.database import Base

    Base.metadata.create_all(sync_engine)
    sync_session = sessionmaker(bind=sync_engine)
    with sync_session() as s:
        s.add(
            Project(
                id=project_id,
                name=project_name,
                source_type="local",
                status="ready",
            )
        )
        auth_module = CodeModule(
            id=uuid.uuid4(),
            project_id=project_id,
            module_type="function",
            qualified_name="src.auth.login",
            short_name="login",
            file_path="src/auth/login.py",
            line_start=1,
            line_end=20,
            signature="def login()",
            is_stale=False,
        )
        other_module = CodeModule(
            id=uuid.uuid4(),
            project_id=project_id,
            module_type="module",
            qualified_name="src.other",
            short_name="other",
            file_path="src/other/util.py",
            line_start=1,
            line_end=10,
            is_stale=False,
        )
        s.add_all([auth_module, other_module])
        s.flush()
        s.add(
            CodeDependency(
                id=uuid.uuid4(),
                project_id=project_id,
                source_module_id=auth_module.id,
                target_module_id=other_module.id,
                dep_type="import",
                is_stale=False,
            )
        )
        s.commit()
        auth_id = str(auth_module.id)
        other_id = str(other_module.id)
    sync_engine.dispose()

    async def _query_code():
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        try:
            factory = async_sessionmaker(engine, expire_on_commit=False)
            async with factory() as session:
                return await code_links.module_code_view(session, project_id, module_node)
        finally:
            await engine.dispose()

    code_view = asyncio.run(_query_code())
    assert [item["id"] for item in code_view["items"]] == [auth_id]
    assert {(e["from_id"], e["to_id"]) for e in code_view["edges"]} == {(auth_id, other_id)}

    # 4) revision 变化触发 reconcile -> 节点 stale、历史保留
    reconcile = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/freshness/reconcile",
        pm,
        payload={"source_revisions": {f"repo:{project_id}": "rev-new"}},
    )
    assert reconcile.status_code == 200, reconcile.text
    assert module_id in reconcile.json()["node_ids"]

    stale_node = _call(client, settings, "GET", f"{BASE}/nodes/{module_id}", pm).json()
    assert stale_node["freshness"] == "stale"
    assert stale_node["status"] == "approved"
    assert stale_node["properties"]["related_requirements"] == ["REQ-001"]
    assert stale_node["source"]["code_refs"][0]["file_path"] == "src/auth"
    assert stale_node["version"] == 2

    revisions = _call(
        client, settings, "GET", f"{BASE}/nodes/{module_id}/revisions", pm
    ).json()
    assert revisions["total"] == 2
    assert [item["action"] for item in revisions["items"]] == ["mark_stale_source", "create"]
    assert revisions["items"][1]["freshness"] == "active"

    # 确保时间字段可用（模型默认 now；仅校验无异常）
    assert datetime.now(UTC).tzinfo is not None
