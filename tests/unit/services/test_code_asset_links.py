"""研发资产代码绑定、派生关联与 Git 证据回归测试。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from reqradar.cognitive_rt.cognition.requirement_code_evidence import (
    collect_requirement_code_evidence,
    format_requirement_code_evidence,
)
from reqradar.ingestion.code_asset_binding import normalize_code_ref
from reqradar.ingestion.linking import build_requirement_links, derive_requirement_code_links
from reqradar.kernel.models import (
    CodeModule,
    GitCommit,
    RequirementCodeLink,
    RequirementDocument,
    RequirementRelease,
    User,
)
from services.api import knowledge_proxy
from services.api.requirement_code_link_sync import (
    build_asset_code_summary,
    recompute_requirement_code_links,
    relations_from_graph,
)
from services.integration import mcp_project_data
from tests.unit.services.test_knowledge_proxy import _scoped_user
from tests.unit.services.test_mcp_identity import FakeServiceClient
from tests.unit.services.test_mcp_optimizations import _context, _register


async def _seed_module(session, pid, *, module_id=None, file_path="pkg/auth.py", content_hash="h1", stale=False):
    module = CodeModule(
        id=module_id or uuid.uuid4(),
        project_id=pid,
        module_type="function",
        qualified_name="pkg.auth.verify_token",
        short_name="verify_token",
        file_path=file_path,
        line_start=1,
        line_end=30,
        content_hash=content_hash,
        is_stale=stale,
    )
    session.add(module)
    await session.flush()
    return module


@pytest.mark.asyncio
async def test_code_ref_validation_and_binding_states(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="binding-states")
    other_id = await seed_project(factory, name="binding-other")
    pid = uuid.UUID(project_id)

    assert normalize_code_ref({"file_path": "./pkg\\auth.py", "line_start": "2"}) == {
        "file_path": "pkg/auth.py",
        "line_start": 2,
    }
    with pytest.raises(ValueError):
        normalize_code_ref({"file_path": "a.py", "line_start": 5, "line_end": 2})

    async with factory() as session:
        module = await _seed_module(session, pid)
        await session.commit()
        module_id = str(module.id)
        other_module = await _seed_module(
            session, uuid.UUID(other_id), file_path="other/x.py", content_hash="h-other"
        )
        await session.commit()
        other_module_id = str(other_module.id)

    enriched = mcp_project_data.validate_code_ref(
        sync_factory, project_id, {"code_module_id": module_id}
    )
    assert enriched["file_path"] == "pkg/auth.py"
    assert enriched["content_hash"] == "h1"
    with pytest.raises(ValueError):
        mcp_project_data.validate_code_ref(sync_factory, project_id, {"code_module_id": other_module_id})
    incomplete = mcp_project_data.validate_code_ref(sync_factory, project_id, {"file_path": "pkg/auth.py"})
    assert "content_hash" not in incomplete

    refs = [
        {"code_module_id": module_id, "file_path": "pkg/auth.py", "content_hash": "h1"},
        {"code_module_id": module_id, "file_path": "pkg/auth.py", "content_hash": "h2"},
        {"file_path": "pkg/auth.py"},
        {"file_path": "pkg/missing.py", "content_hash": "h1"},
        {},
    ]
    states = mcp_project_data.read_code_binding_states(sync_factory, project_id, refs)
    assert states[0]["status"] == "active" and states[0]["stale"] is False
    assert states[1]["status"] == "stale" and states[1]["reason"] == "content_hash_mismatch"
    assert states[2]["status"] == "unverified" and states[2]["stale"] is False
    assert states[3]["status"] == "stale" and states[3]["reason"] == "code_module_not_found"
    assert states[4]["status"] == "unbound" and states[4]["stale"] is False

    async with factory() as session:
        module = await session.get(CodeModule, uuid.UUID(module_id))
        module.is_stale = True
        await session.commit()
    stale_state = mcp_project_data.read_code_binding_states(sync_factory, project_id, [refs[0]])[0]
    assert stale_state["status"] == "stale"
    assert stale_state["reason"] == "code_module_stale"


@pytest.mark.asyncio
async def test_propose_knowledge_validates_code_ref_and_records_commit_evidence(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="propose-code-ref")
    other_id = await seed_project(factory, name="propose-code-ref-other")
    pid = uuid.UUID(project_id)
    async with factory() as session:
        module = await _seed_module(session, pid)
        other_module = await _seed_module(session, uuid.UUID(other_id), file_path="other/x.py")
        await session.commit()
        module_id = str(module.id)
        other_module_id = str(other_module.id)

    class CodeRefClient(FakeServiceClient):
        async def get_knowledge_node(self, principal, node_id):
            return {
                "node_id": node_id,
                "project_id": project_id,
                "type": "Requirement",
                "status": "approved",
                "is_deleted": False,
                "version": 1,
            }

    client = CodeRefClient()
    tools, _, _ = _register(client, db_factory=sync_factory)
    tokens = _context(project_id)
    try:
        ok = await tools["propose_knowledge"](
            operation_id="op-code-ref-1",
            entity_type="CodeSnippet",
            title="verify_token",
            content="def verify_token(...)",
            properties={
                "name": "verify_token",
                "type": "function",
                "responsibility": "校验令牌",
                "file_path": "pkg/auth.py",
            },
            requirement_id="req-1",
            git_commit="abc123",
            source={"code_ref": {"code_module_id": module_id, "line_start": 1}},
        )
        assert ok["submission_id"] == "sub-1"
        payload_items = client.calls[-1][3]
        node_source = payload_items[0]["payload"]["source"]
        assert node_source["code_ref"]["file_path"] == "pkg/auth.py"
        assert node_source["code_ref"]["content_hash"] == "h1"
        assert node_source["code_ref"]["git_commit"] == "abc123"
        edge_props = payload_items[1]["payload"]["properties"]
        assert edge_props["git_commit"] == "abc123"
        assert edge_props["relation_basis"] == "mcp_dev_attachment"

        cross = await tools["propose_knowledge"](
            operation_id="op-code-ref-2",
            entity_type="CodeSnippet",
            title="跨项目",
            content="x",
            properties={
                "name": "x",
                "type": "function",
                "responsibility": "x",
                "file_path": "other/x.py",
            },
            source={"code_ref": {"code_module_id": other_module_id}},
        )
        assert "error" in cross
        assert "code_module_id" in cross["error"]["message"]

        incomplete = await tools["propose_knowledge"](
            operation_id="op-code-ref-3",
            entity_type="CodeSnippet",
            title="不完整引用",
            content="x",
            properties={
                "name": "verify_token",
                "type": "function",
                "responsibility": "校验令牌",
                "file_path": "pkg/auth.py",
            },
            source={"code_ref": {"file_path": "pkg/auth.py"}},
        )
        assert incomplete["submission_id"] == "sub-1"
        assert "content_hash" not in client.calls[-1][3][0]["payload"]["source"]["code_ref"]

        multi = await tools["propose_knowledge"](
            operation_id="op-code-ref-4",
            entity_type="CodeSnippet",
            title="多代码引用",
            content="def verify_token(...)",
            properties={
                "name": "verify_token",
                "type": "function",
                "responsibility": "校验令牌",
                "file_path": "pkg/auth.py",
            },
            source={
                "code_refs": [
                    {"code_module_id": module_id},
                    {"file_path": "pkg/auth.py"},
                ]
            },
        )
        assert multi["submission_id"] == "sub-1"
        refs_out = client.calls[-1][3][0]["payload"]["source"]["code_refs"]
        assert refs_out[0]["content_hash"] == "h1"
        assert "content_hash" not in refs_out[1]

        cross_refs = await tools["propose_knowledge"](
            operation_id="op-code-ref-5",
            entity_type="CodeSnippet",
            title="跨项目多引用",
            content="x",
            properties={
                "name": "x",
                "type": "function",
                "responsibility": "x",
                "file_path": "other/x.py",
            },
            source={"code_refs": [{"code_module_id": other_module_id}]},
        )
        assert "error" in cross_refs
        assert "code_refs[0]" in cross_refs["error"]["message"]
    finally:
        from services.integration.mcp_identity import reset_mcp_context

        reset_mcp_context(tokens)


@pytest.mark.asyncio
async def test_list_project_knowledge_exposes_code_ref_and_stale_marker(runtime_pg, seed_project, monkeypatch):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="api-binding")
    pid = uuid.UUID(project_id)
    async with factory() as session:
        module = await _seed_module(session, pid, content_hash="current")
        await session.commit()
        module_id = str(module.id)

    node = {
        "node_id": "asset-1",
        "project_id": project_id,
        "type": "CodeSnippet",
        "title": "verify_token",
        "content": "校验令牌",
        "freshness": "active",
        "status": "approved",
        "source": {
            "origin": "mcp",
            "code_ref": {
                "code_module_id": module_id,
                "file_path": "pkg/auth.py",
                "line_start": 1,
                "content_hash": "old-hash",
            },
        },
        "properties": {"name": "verify_token", "type": "function", "responsibility": "校验", "file_path": "pkg/auth.py"},
    }
    fake_client = AsyncMock()
    fake_client.list_nodes = AsyncMock(return_value={"items": [node], "total": 1, "has_more": False})
    fake_client.stats = AsyncMock(return_value={"by_type": {"CodeSnippet": 1}, "by_freshness": {"active": 1}})
    monkeypatch.setattr(knowledge_proxy, "knowledge_client", fake_client)

    async with factory() as session:
        result = await knowledge_proxy.list_project_knowledge(
            _scoped_user(project_id), project_id, limit=10, offset=0, db=session
        )
    item = result["items"][0]
    assert item["source"]["code_ref"]["code_module_id"] == module_id
    assert item["freshness"] == "active"
    assert item["code_binding"]["status"] == "stale"
    assert item["code_binding"]["reason"] == "content_hash_mismatch"
    assert item["code_stale"] is True


@pytest.mark.asyncio
async def test_derive_requirement_code_links_idempotent_and_preserves_rule_links(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="derive-links")
    pid = uuid.UUID(project_id)
    req_id = uuid.uuid4()
    other_req_id = uuid.uuid4()
    async with factory() as session:
        module = await _seed_module(session, pid, content_hash="h1")
        await session.flush()
        module_id = module.id
        session.add(
            RequirementCodeLink(
                project_id=pid,
                requirement_node_id=other_req_id,
                requirement_key="RULE-1",
                code_module_id=module_id,
                link_type="rule_match",
                confidence=0.9,
                evidence="ModuleProfile 关联命中",
                evidence_json={"signal": "module_profile_related_requirements"},
                rule_version="links-v1",
            )
        )
        await session.commit()

    relations = [
        {
            "requirement_node_id": str(req_id),
            "requirement_key": "REQ-1",
            "asset_node_id": "asset-1",
            "code_ref": {
                "code_module_id": str(module_id),
                "file_path": "pkg/auth.py",
                "content_hash": "h1",
            },
        }
    ]
    async with factory() as session:
        first = await derive_requirement_code_links(session, pid, relations=relations)
        await session.commit()
    assert first["created"] == 1 and first["generated"] == 1
    async with factory() as session:
        again = await derive_requirement_code_links(session, pid, relations=relations)
        await session.commit()
    assert again["created"] == 0 and again["updated"] == 1 and again["stale"] == 0

    async with factory() as session:
        rows = list((await session.execute(select(RequirementCodeLink))).scalars().all())
    derived = [r for r in rows if r.requirement_node_id == req_id]
    old_rule = [r for r in rows if r.requirement_node_id == other_req_id]
    assert len(derived) == 1
    assert derived[0].link_type == "rule_match"
    assert derived[0].evidence_json["source_kind"] == "derived"
    assert derived[0].evidence_json["asset_node_id"] == "asset-1"
    assert derived[0].confidence == 0.95
    assert len(old_rule) == 1 and old_rule[0].is_stale is False

    async with factory() as session:
        stale = await derive_requirement_code_links(session, pid, relations=[])
        await session.commit()
    assert stale["stale"] == 1
    async with factory() as session:
        link = (
            await session.execute(
                select(RequirementCodeLink).where(
                    RequirementCodeLink.project_id == pid,
                    RequirementCodeLink.requirement_node_id == req_id,
                )
            )
        ).scalar_one()
        assert link.is_stale is True
        old = (
            await session.execute(
                select(RequirementCodeLink).where(
                    RequirementCodeLink.project_id == pid,
                    RequirementCodeLink.requirement_node_id == other_req_id,
                )
            )
        ).scalar_one()
        assert old.is_stale is False


def test_build_requirement_links_marks_rule_output_as_candidate():
    req = {
        "node_id": str(uuid.uuid4()),
        "requirement_key": "REQ-1",
        "title": "登录",
        "content": "LoginService 校验",
        "properties": {},
    }
    module = {
        "id": str(uuid.uuid4()),
        "file_path": "login.py",
        "qualified_name": "login.LoginService",
        "short_name": "LoginService",
        "module_type": "class",
    }
    links = build_requirement_links([req], [module], [])
    assert links and all(link["candidate"] is True for link in links)
    assert all(link["source_kind"] == "rule_candidate" for link in links)


@pytest.mark.asyncio
async def test_recompute_requirement_code_links_from_approved_graph(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="recompute-links")
    pid = uuid.UUID(project_id)
    async with factory() as session:
        module = await _seed_module(session, pid, content_hash="h1")
        await session.commit()
        module_id = str(module.id)
        req_id = str(uuid.uuid4())
        asset_id = str(uuid.uuid4())

    explorer = {
        "nodes": [
            {
                "node_id": req_id,
                "node_type": "Requirement",
                "title": "登录",
                "requirement_key": "REQ-GRAPH:v1",
            },
            {
                "node_id": asset_id,
                "node_type": "CodeSnippet",
                "title": "verify_token",
                "source": {
                    "code_ref": {
                        "code_module_id": module_id,
                        "file_path": "pkg/auth.py",
                        "content_hash": "h1",
                    }
                },
            },
        ],
        "edges": [{"source": req_id, "target": asset_id, "edge_type": "implements"}],
    }
    relations = relations_from_graph(pid, explorer)
    assert len(relations) == 1 and relations[0]["requirement_key"] == "REQ-GRAPH:v1"

    class FakeKnowledge:
        service_id = "api-service"

        async def graph_explorer(self, principal, *, project_id, status="approved", limit=5000):
            assert status == "approved"
            return explorer

        async def get_node(self, principal, node_id):
            for node in explorer["nodes"]:
                if node["node_id"] == node_id:
                    return {
                        **node,
                        "project_id": project_id,
                        "type": node["node_type"],
                    }
            raise KeyError(node_id)

        async def graph_neighbors(self, principal, *, project_id, node_id, depth=1, limit=10):
            if node_id == req_id:
                return {"items": [explorer["nodes"][1] | {"edge_types": ["implements"]}]}
            return {"items": [explorer["nodes"][0] | {"edge_types": ["implements"]}]}

    fake_knowledge = FakeKnowledge()
    async with factory() as session:
        stats = await recompute_requirement_code_links(session, project_id, fake_knowledge)
        await session.commit()
    assert stats["relations"] == 1 and stats["created"] == 1
    async with factory() as session:
        stats_again = await recompute_requirement_code_links(session, project_id, fake_knowledge)
        await session.commit()
    assert stats_again["created"] == 0 and stats_again["updated"] == 1

    async with factory() as session:
        summary = await build_asset_code_summary(
            session, project_id, [asset_id, "missing-node"], fake_knowledge
        )
    assert summary["items"][asset_id]["stale"] is False
    assert summary["items"][asset_id]["requirements"][0]["requirement_key"] == "REQ-GRAPH:v1"
    assert "missing-node" not in summary["items"]
    async with factory() as session:
        empty = await build_asset_code_summary(session, project_id, [], fake_knowledge)
    assert empty["items"] == {}

    # 跨项目节点过滤
    other_project = await seed_project(factory, name="recompute-other")

    class CrossProjectKnowledge(FakeKnowledge):
        async def get_node(self, principal, node_id):
            return {
                "node_id": node_id,
                "project_id": other_project,
                "node_type": "CodeSnippet",
                "source": {"code_ref": {"code_module_id": module_id}},
            }

    async with factory() as session:
        cross = await build_asset_code_summary(
            session, project_id, [asset_id], CrossProjectKnowledge()
        )
    assert cross["items"] == {}


@pytest.mark.asyncio
async def test_internal_recompute_endpoint_requires_key_and_is_idempotent(runtime_pg, seed_project, monkeypatch):
    from fastapi import HTTPException

    from services.api import app as api_app

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="recompute-endpoint")
    monkeypatch.setenv("INTERNAL_API_KEY", "test-key")

    class EmptyGraph:
        service_id = "api-service"

        async def graph_explorer(self, principal, *, project_id, status="approved", limit=5000):
            return {"nodes": [], "edges": []}

    monkeypatch.setattr(knowledge_proxy, "knowledge_client", EmptyGraph())
    async with factory() as session:
        with pytest.raises(HTTPException) as exc:
            await api_app.internal_recompute_requirement_code_links(
                project_id, SimpleNamespace(headers={}), session
            )
        assert exc.value.status_code == 401
        result = await api_app.internal_recompute_requirement_code_links(
            project_id,
            SimpleNamespace(headers={"X-Internal-API-Key": "test-key"}),
            session,
        )
    assert result["project_id"] == project_id
    assert result["created"] == 0 and result["stale"] == 0


@pytest.mark.asyncio
async def test_notify_code_links_retry_is_best_effort(monkeypatch):
    import httpx

    from reqradar.knowledge_svc.application import submit as submit_app

    calls = {"count": 0}

    class FakeResponse:
        status_code = 503

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None):
            calls["count"] += 1
            return FakeResponse()

    monkeypatch.setenv("API_SERVICE_URL", "http://api.test")
    monkeypatch.setenv("INTERNAL_API_KEY", "key")
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: FakeClient())
    batch = SimpleNamespace(
        items=[SimpleNamespace(item_type="edge", entity_type="implements", payload={})]
    )
    assert await submit_app._safe_notify_code_links_recompute(uuid.uuid4(), batch) is False
    assert calls["count"] == 2
    assert await submit_app._safe_notify_code_links_recompute(
        uuid.uuid4(), SimpleNamespace(items=[SimpleNamespace(item_type="node", entity_type="Glossary")])
    ) is False

    # 第一次 503、第二次成功：重试后返回 True
    attempts = {"count": 0}

    class RetryResponse:
        def __init__(self, status_code):
            self.status_code = status_code

    class RetryClient(FakeClient):
        async def post(self, url, headers=None):
            attempts["count"] += 1
            return RetryResponse(503 if attempts["count"] == 1 else 200)

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: RetryClient())
    batch = SimpleNamespace(
        items=[SimpleNamespace(item_type="node", entity_type="CodeSnippet", payload={})]
    )
    assert await submit_app._safe_notify_code_links_recompute(uuid.uuid4(), batch) is True
    assert attempts["count"] == 2


@pytest.mark.asyncio
async def test_module_recent_commits_and_requirement_signals(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="git-commits")
    other_id = await seed_project(factory, name="git-other")
    pid = uuid.UUID(project_id)
    async with factory() as session:
        module = await _seed_module(session, pid, file_path="pkg/auth.py", content_hash="h1")
        await session.flush()
        module_id = module.id
        session.add_all(
            [
                GitCommit(
                    project_id=pid,
                    commit_hash="c1",
                    author="Alice",
                    author_email="alice@example.com",
                    committed_at=__import__("datetime").datetime(
                        2026, 1, 2, tzinfo=__import__("datetime").UTC
                    ),
                    message="feat: login\n\nRequirement-Key: REQ-1",
                    changed_files=[{"path": "pkg/auth.py", "additions": 3, "deletions": 1}],
                ),
                GitCommit(
                    project_id=pid,
                    commit_hash="c2",
                    author="Bob",
                    author_email="bob@example.com",
                    committed_at=__import__("datetime").datetime(
                        2026, 1, 1, tzinfo=__import__("datetime").UTC
                    ),
                    message="chore: docs",
                    changed_files=[{"path": "README.md", "additions": 1, "deletions": 0}],
                ),
                GitCommit(
                    project_id=uuid.UUID(other_id),
                    commit_hash="c3",
                    author="Other",
                    committed_at=__import__("datetime").datetime(
                        2026, 1, 3, tzinfo=__import__("datetime").UTC
                    ),
                    message="Requirement-Key: REQ-1",
                    changed_files=[{"path": "pkg/auth.py", "additions": 1, "deletions": 0}],
                ),
            ]
        )
        await session.commit()

    result = mcp_project_data.read_module_recent_commits(
        sync_factory, project_id, module_ids=[str(module_id)], limit=1
    )
    assert result["total"] == 1 and len(result["items"]) == 1
    commit = result["items"][0]
    assert commit["commit_hash"] == "c1"
    assert commit["author"] == "Alice"
    assert "author_email" not in commit
    assert commit["requirement_keys"] == ["REQ-1"]
    assert commit["changed_files"][0]["path"] == "pkg/auth.py"

    empty = mcp_project_data.read_module_recent_commits(
        sync_factory, project_id, file_paths=["pkg/missing.py"]
    )
    assert empty == {"items": [], "total": 0, "truncated": False}

    matched = mcp_project_data.match_commit_requirement_signals(
        result["items"],
        [
            {"node_id": "req-1", "requirement_key": "REQ-1"},
            {"node_id": "req-2", "requirement_key": "REQ-OTHER"},
        ],
    )
    assert matched[0]["requirement_signals"][0]["requirement_node_id"] == "req-1"
    unknown = mcp_project_data.match_commit_requirement_signals(
        result["items"], [{"node_id": "req-2", "requirement_key": "REQ-OTHER"}]
    )
    assert unknown[0]["requirement_signals"] == []


@pytest.mark.asyncio
async def test_search_knowledge_and_task_context_expand_relations(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="mcp-expansion")
    pid = uuid.UUID(project_id)
    req_id = str(uuid.uuid4())
    asset_id = str(uuid.uuid4())
    async with factory() as session:
        module = await _seed_module(session, pid, content_hash="current")
        await session.flush()
        module_id = module.id
        session.add(
            RequirementCodeLink(
                project_id=pid,
                requirement_node_id=uuid.UUID(req_id),
                requirement_key="REQ-1",
                code_module_id=module_id,
                link_type="rule_match",
                confidence=0.95,
                evidence="已确认需求关联研发资产",
                evidence_json={
                    "signal": "confirmed_requirement_asset",
                    "source_kind": "derived",
                    "asset_node_id": asset_id,
                },
                rule_version="derive-asset-binding-v1",
            )
        )
        session.add(
            GitCommit(
                project_id=pid,
                commit_hash="c1",
                author="Alice",
                author_email="alice@example.com",
                committed_at=__import__("datetime").datetime(
                    2026, 1, 2, tzinfo=__import__("datetime").UTC
                ),
                message="fix login\nRequirement-Key: REQ-1",
                changed_files=[{"path": "pkg/auth.py", "additions": 2, "deletions": 0}],
            )
        )
        await session.commit()

    requirement_item = {
        "node_id": req_id,
        "project_id": project_id,
        "type": "Requirement",
        "node_type": "Requirement",
        "title": "登录需求",
        "content": "登录",
        "requirement_key": "REQ-1",
        "properties": {"priority": "P1", "module": "auth"},
        "source": {"origin": "import"},
        "status": "approved",
        "freshness": "active",
    }
    asset_item = {
        "node_id": asset_id,
        "project_id": project_id,
        "type": "CodeSnippet",
        "node_type": "CodeSnippet",
        "title": "verify_token",
        "content": "校验令牌",
        "properties": {
            "name": "verify_token",
            "type": "function",
            "responsibility": "校验令牌",
            "file_path": "pkg/auth.py",
        },
        "source": {
            "origin": "mcp",
            "code_ref": {
                "code_module_id": str(module_id),
                "file_path": "pkg/auth.py",
                "line_start": 1,
                "content_hash": "old",
            },
        },
        "status": "approved",
        "freshness": "active",
    }

    class ExpandClient(FakeServiceClient):
        async def query_knowledge(self, project_id, query, knowledge_types=None, top_k=10, **kwargs):
            return {"fused": [requirement_item, asset_item]}

        async def graph_neighbors(self, principal, **kwargs):
            node_id = kwargs.get("node_id")
            if node_id == req_id:
                return {"items": [asset_item | {"edge_types": ["implements"]}]}
            return {"items": [requirement_item | {"edge_types": ["implements"]}]}

        async def list_knowledge(self, principal, project_id, *, params=None):
            if (params or {}).get("node_type") == "CodeSnippet":
                return {"items": [asset_item]}
            return {"items": []}

        async def get_project_cognition(self, principal, project_id, **kwargs):
            return {
                "profile_status": "ready",
                "knowledge_total": 2,
                "by_type": {"Requirement": 1, "CodeSnippet": 1, "ModuleProfile": 0},
                "source_revisions": {},
            }

        async def get_knowledge_stats(self, principal, project_id):
            return {"approved": 2}

    client = ExpandClient()
    tools, _, _ = _register(client, db_factory=sync_factory)
    tokens = _context(project_id)
    try:
        search = await tools["search_knowledge"](
            query="登录", preset="all", expand_links=True, link_limit=5
        )
        assert search["relations"]["confirmed"]
        assert any(
            item.get("relation_kind") == "requirement_asset"
            and item["asset"]["node_id"] == asset_id
            and item["stale"] is True
            for item in search["relations"]["confirmed"]
        )
        assert search["relations"]["stale"]
        asset_entry = next(
            item for item in search["relations"]["confirmed"] if item.get("relation_kind") == "asset_context"
        )
        assert asset_entry["stale"] is True
        assert asset_entry["requirements"][0]["node_id"] == req_id
        assert asset_entry["commits"][0]["status"] == "candidate"

        req_entries = [
            item for item in search["relations"]["confirmed"] if item.get("relation_kind") == "requirement_code_module"
        ]
        assert req_entries
        assert req_entries[0]["commits"][0]["status"] == "confirmed"

        legacy = await tools["search_knowledge"](
            query="登录", preset="all", expand_links=False
        )
        assert "relations" not in legacy

        task = await tools["get_task_context"](task="登录校验", detail_level="summary")
        assert "relations" in task
        assert task["relations"]["confirmed"] or task["relations"]["candidates"]
        assert "code_asset_stale_present" in (task.get("warnings") or [])
    finally:
        from services.integration.mcp_identity import reset_mcp_context

        reset_mcp_context(tokens)


@pytest.mark.asyncio
async def test_cognitive_requirement_code_evidence_and_format(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="cognitive-evidence")
    pid = uuid.UUID(project_id)
    doc_id = 1
    user_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            User(
                id=user_id,
                username="evidence-user",
                email="evidence@example.com",
                hashed_password="x",
            )
        )
        await session.flush()
        module = await _seed_module(session, pid, content_hash="current")
        await session.flush()
        module_id = module.id
        session.add(
            GitCommit(
                project_id=pid,
                commit_hash="c1",
                author="Alice",
                committed_at=__import__("datetime").datetime(
                    2026, 1, 2, tzinfo=__import__("datetime").UTC
                ),
                message="Requirement-Key: REQ-1",
                changed_files=[{"path": "pkg/auth.py", "additions": 1, "deletions": 0}],
            )
        )
        session.add(
            RequirementDocument(
                id=doc_id,
                project_id=pid,
                user_id=user_id,
                title="登录",
                consolidated_text="登录需求正文",
                status="ready",
                release_code="REL-1",
                version=1,
            )
        )
        release = RequirementRelease(
            project_id=pid,
            user_id=user_id,
            release_code="REL-1",
            version=2,
            title="登录",
            content="登录需求正文",
            context_json={"requirement_document_id": doc_id},
            status="published",
        )
        session.add(release)
        await session.flush()
        release_id = release.id
        await session.commit()

    asset_node = {
        "node_id": "asset-1",
        "project_id": project_id,
        "node_type": "CodeSnippet",
        "title": "verify_token",
        "source": {
            "code_ref": {
                "code_module_id": str(module_id),
                "file_path": "pkg/auth.py",
                "line_start": 1,
                "content_hash": "old",
            }
        },
    }

    class EvidenceClient:
        service_id = "cognitive-rt"

        async def list_nodes(self, principal, *, params=None):
            assert (params or {}).get("requirement_key") == "REL-1:v2"
            return {"items": [{"node_id": "req-1", "requirement_key": "REL-1:v2"}]}

        async def graph_neighbors(self, principal, **kwargs):
            return {"items": [asset_node | {"edge_types": ["implements"]}]}

    evidence = await collect_requirement_code_evidence(
        sync_db_session_factory=sync_factory,
        knowledge_client=EvidenceClient(),
        project_id=project_id,
        release_ids=[release_id],
    )
    assert len(evidence) == 1
    assert evidence[0]["stale"] is True
    assert evidence[0]["provenance"] == "confirmed_requirement_asset"
    assert evidence[0]["commits"][0]["commit_hash"] == "c1"
    text = format_requirement_code_evidence(evidence)
    assert "待复核" in text and "verify_token" in text and "confirmed_requirement_asset" in text
    assert format_requirement_code_evidence([]) == ""
    assert text.count("登录需求正文") == 0

    class EmptyClient(EvidenceClient):
        async def graph_neighbors(self, principal, **kwargs):
            return {"items": []}

    none = await collect_requirement_code_evidence(
        sync_db_session_factory=sync_factory,
        knowledge_client=EmptyClient(),
        project_id=project_id,
        release_ids=[release_id],
    )
    assert none == []

    # 多版本输入按选中版本读取并合并去重
    evidence_client = EvidenceClient()

    class MultiEvidenceClient(evidence_client.__class__):
        async def list_nodes(self, principal, *, params=None):
            key = (params or {}).get("requirement_key")
            assert key in {"REL-1:v2", "REL-1:v3"}
            return {"items": [{"node_id": f"req-{key}", "requirement_key": key}]}

    async with factory() as session:
        v3 = RequirementRelease(
            project_id=pid,
            user_id=user_id,
            release_code="REL-1",
            version=3,
            title="登录",
            content="登录需求正文 v3",
            context_json={"requirement_document_id": doc_id},
            status="published",
        )
        session.add(v3)
        await session.commit()
        v3_id = v3.id

    merged = await collect_requirement_code_evidence(
        sync_db_session_factory=sync_factory,
        knowledge_client=MultiEvidenceClient(),
        project_id=project_id,
        release_ids=[release_id, v3_id],
    )
    assert len(merged) == 2
    assert {item["requirement_key"] for item in merged} == {"REL-1:v2", "REL-1:v3"}
