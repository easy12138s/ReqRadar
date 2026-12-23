"""T0.4 knowledge_node_revision 集成测试（真实 PG + AGE）。"""

from __future__ import annotations

import json
import urllib.parse
import uuid

from reqradar.knowledge_svc.application.internal_auth import build_signed_headers
from reqradar.knowledge_svc.application.principal import PrincipalContext

BASE = "/internal/v2/knowledge"


def _principal(project_id: uuid.UUID, role: str = "pm", **kw) -> PrincipalContext:
    return PrincipalContext(
        actor_id=kw.pop("actor_id", "user-1"),
        role=role,
        project_scope=frozenset({project_id}) if kw.pop("scoped", True) else None,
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
    return _call(
        client,
        settings,
        "POST",
        f"{BASE}/batches/{batch_id}/approve",
        pm,
        payload={"review_comment": "ok"},
    )


def _submit_glossary(client, settings, pm, project_id, *, title, content, extra=None):
    resp = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "submit_knowledge",
            "operation_id": f"op-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": "Glossary",
                    "payload": {
                        "title": title,
                        "content": content,
                        "properties": {"term": title, "definition": content, **(extra or {})},
                        "tags": ["rev"],
                        "source": {"origin": "user"},
                    },
                }
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    approved = _approve(client, settings, pm, resp.json()["batch_id"])
    assert approved.status_code == 200, approved.text
    return approved.json()["created"][0]["node_id"]


def _revisions(client, settings, pm, node_id, **params):
    resp = _call(
        client,
        settings,
        "GET",
        f"{BASE}/nodes/{node_id}/revisions",
        pm,
        params=params or None,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_revision_create_update_restore_verify_mark_stale(
    client, settings, project_id, test_dsn
):
    from reqradar.knowledge_svc.knowledge.models import KnowledgeNode, KnowledgeNodeRevision
    from reqradar.knowledge_svc.knowledge.revisions import record_revision

    pm = _principal(project_id)
    title = f"版本术语-{uuid.uuid4().hex[:8]}"
    node_id = _submit_glossary(client, settings, pm, project_id, title=title, content="初始内容")

    revs = _revisions(client, settings, pm, node_id)
    assert revs["total"] == 1
    assert revs["items"][0]["version"] == 1
    assert revs["items"][0]["action"] == "create"
    assert revs["items"][0]["content"] == "初始内容"

    # update -> revision v2
    upd = _call(
        client,
        settings,
        "POST",
        f"{BASE}/submit",
        pm,
        payload={
            "project_id": str(project_id),
            "batch_type": "submit_knowledge",
            "operation_id": f"op-{uuid.uuid4()}",
            "items": [
                {
                    "item_type": "node",
                    "action": "update",
                    "entity_type": "Glossary",
                    "payload": {
                        "node_id": node_id,
                        "title": title,
                        "content": "更新内容",
                        "properties": {"term": title, "definition": "更新内容"},
                        "tags": ["rev"],
                        "source": {"origin": "user"},
                    },
                }
            ],
        },
    )
    assert upd.status_code == 200, upd.text
    approved = _approve(client, settings, pm, upd.json()["batch_id"])
    assert approved.status_code == 200, approved.text
    revs = _revisions(client, settings, pm, node_id)
    assert revs["total"] == 2
    assert revs["items"][0]["version"] == 2
    assert revs["items"][0]["action"] == "update"
    assert revs["items"][0]["content"] == "更新内容"

    # 单版本完整快照
    v1 = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}/revisions/1", pm)
    assert v1.status_code == 200, v1.text
    assert v1.json()["content"] == "初始内容"
    assert v1.json()["content_truncated"] is False

    # restore -> 新版本 v3，内容回到 v1，状态/新鲜度不变
    before = _call(client, settings, "GET", f"{BASE}/nodes/{node_id}", pm).json()
    restored = _call(
        client,
        settings,
        "POST",
        f"{BASE}/nodes/{node_id}/restore",
        pm,
        payload={"version": 1, "operation_id": f"restore-{uuid.uuid4()}"},
    )
    assert restored.status_code == 200, restored.text
    restored_node = restored.json()
    assert restored_node["version"] == 3
    assert restored_node["content"] == "初始内容"
    assert restored_node["status"] == before["status"]
    assert restored_node["freshness"] == before["freshness"]
    assert restored_node["source"]["restored_from_version"] == 1
    revs = _revisions(client, settings, pm, node_id)
    assert revs["items"][0]["version"] == 3
    assert revs["items"][0]["action"] == "restore"
    assert revs["items"][0]["content"] == "初始内容"

    # 幂等：重复写同 (node_id, version) 不报错、不重复插入
    import asyncio

    async def _duplicate_revision():
        from sqlalchemy import func, select
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        engine = create_async_engine(test_dsn)
        try:
            factory = async_sessionmaker(engine, expire_on_commit=False)
            async with factory() as session:
                node = (
                    await session.execute(
                        select(KnowledgeNode).where(KnowledgeNode.id == uuid.UUID(node_id))
                    )
                ).scalar_one()
                await record_revision(
                    session, node, action="restore", actor="pm-1"
                )
                await record_revision(
                    session, node, action="restore", actor="pm-1"
                )
                await session.commit()
                count = (
                    await session.execute(
                        select(func.count())
                        .select_from(KnowledgeNodeRevision)
                        .where(KnowledgeNodeRevision.node_id == uuid.UUID(node_id))
                    )
                ).scalar_one()
                return int(count)
        finally:
            await engine.dispose()

    assert asyncio.run(_duplicate_revision()) == 3

    # verify -> v4
    verified = _call(
        client, settings, "POST", f"{BASE}/nodes/{node_id}/verify", pm, payload={}
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["version"] == 4
    revs = _revisions(client, settings, pm, node_id)
    assert revs["items"][0]["version"] == 4
    assert revs["items"][0]["action"] == "verify"

    # mark_stale -> v5
    admin = _principal(project_id, role="admin")
    marked = _call(
        client,
        settings,
        "POST",
        f"{BASE}/governance/mark-stale",
        admin,
        params={"project_id": str(project_id), "stale_after_days": 0},
    )
    assert marked.status_code == 200, marked.text
    assert node_id in marked.json()["node_ids"]
    revs = _revisions(client, settings, pm, node_id)
    assert revs["items"][0]["version"] == 5
    assert revs["items"][0]["action"] == "mark_stale"
    assert revs["items"][0]["freshness"] == "stale"


def test_revision_supersede_requirement_sync_archive_restore_permission(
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
    payload = {
        "project_id": str(project_id),
        "operation_id": f"sync-{uuid.uuid4()}",
        "external_id": external_id,
        "title": "需求版本历史",
        "content": "需求正文 v1",
        "priority": "P1",
        "module": "auth",
        "release_id": str(uuid.uuid4()),
    }
    first = _call(
        client, settings, "POST", f"{BASE}/requirements/sync", sync_agent, payload=payload
    )
    assert first.status_code == 200, first.text
    approved1 = _approve(client, settings, pm, first.json()["batch_id"])
    assert approved1.status_code == 200, approved1.text
    node1 = approved1.json()["created"][0]["node_id"]
    revs = _revisions(client, settings, pm, node1)
    assert revs["total"] == 1 and revs["items"][0]["action"] == "create"

    # 新版本释放 -> supersedes 旧节点：旧节点 version+1 action=supersede
    new_payload = {
        "project_id": str(project_id),
        "operation_id": f"sync-{uuid.uuid4()}",
        "external_id": f"release-{uuid.uuid4()}",
        "title": "需求版本历史 v2",
        "content": "需求正文 v2",
        "priority": "P1",
        "module": "auth",
        "release_id": str(uuid.uuid4()),
        "supersedes_external_id": external_id,
    }
    second = _call(
        client, settings, "POST", f"{BASE}/requirements/sync", sync_agent, payload=new_payload
    )
    assert second.status_code == 200, second.text
    approved2 = _approve(client, settings, pm, second.json()["batch_id"])
    assert approved2.status_code == 200, approved2.text
    revs = _revisions(client, settings, pm, node1)
    assert revs["total"] == 2
    assert revs["items"][0]["version"] == 2
    assert revs["items"][0]["action"] == "supersede"
    assert revs["items"][0]["freshness"] == "superseded"

    # requirement_sync 归档 -> v3 action=requirement_sync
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
    revs = _revisions(client, settings, pm, node1)
    assert revs["items"][0]["version"] == 3
    assert revs["items"][0]["action"] == "requirement_sync"
    assert revs["items"][0]["status"] == "archived"

    # 归档节点 restore -> 409 NODE_NOT_RESTORABLE
    restore_archived = _call(
        client,
        settings,
        "POST",
        f"{BASE}/nodes/{node1}/restore",
        pm,
        payload={"version": 1, "operation_id": f"restore-{uuid.uuid4()}"},
    )
    assert restore_archived.status_code == 409, restore_archived.text
    assert restore_archived.json()["error"]["code"] == "NODE_NOT_RESTORABLE"

    # 单节点 archive -> action=archive
    node_b = _submit_glossary(
        client, settings, pm, project_id, title=f"归档术语-{uuid.uuid4().hex[:6]}", content="内容"
    )
    arch = _call(client, settings, "POST", f"{BASE}/nodes/{node_b}/archive", pm, params={"reason": "test"})
    assert arch.status_code == 200, arch.text
    revs_b = _revisions(client, settings, pm, node_b)
    assert revs_b["total"] == 2
    assert revs_b["items"][0]["action"] == "archive"
    assert revs_b["items"][0]["status"] == "archived"

    # viewer 不能 restore
    node_c = _submit_glossary(
        client, settings, pm, project_id, title=f"只读术语-{uuid.uuid4().hex[:6]}", content="内容"
    )
    viewer = _principal(project_id, role="viewer")
    forbidden = _call(
        client,
        settings,
        "POST",
        f"{BASE}/nodes/{node_c}/restore",
        viewer,
        payload={"version": 1, "operation_id": "viewer-restore"},
    )
    assert forbidden.status_code == 403, forbidden.text


def test_revision_archive_project_bulk(client, settings, project_id):
    pm = _principal(project_id)
    node_id = _submit_glossary(
        client, settings, pm, project_id, title=f"项目归档术语-{uuid.uuid4().hex[:6]}", content="内容"
    )
    archived = _call(
        client,
        settings,
        "POST",
        f"{BASE}/projects/{project_id}/archive",
        pm,
        params={"reason": "project_deleted"},
    )
    assert archived.status_code == 200, archived.text
    assert node_id in archived.json()["node_ids"]
    revs = _revisions(client, settings, pm, node_id)
    assert revs["total"] == 2
    assert revs["items"][0]["version"] == 2
    assert revs["items"][0]["action"] == "archive_project"
    assert revs["items"][0]["status"] == "archived"
