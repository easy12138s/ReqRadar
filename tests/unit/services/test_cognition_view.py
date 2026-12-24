"""T2.1 认知读模型与 Portfolio 单元测试。"""

from __future__ import annotations

import pytest

from services.api import cognition_view, knowledge_proxy


def _user():
    return {"user_id": "u-1", "username": "tester", "role": "user"}


def test_compute_dimension_status_rules():
    assert cognition_view.compute_dimension_status(0, 0, 0, 0, False) == "empty"
    assert cognition_view.compute_dimension_status(0, 0, 0, 0, True) == "partial"
    assert cognition_view.compute_dimension_status(2, 0, 0, 0, False) == "ready"
    assert cognition_view.compute_dimension_status(2, 1, 0, 0, False) == "stale"
    assert cognition_view.compute_dimension_status(2, 1, 1, 0, False) == "conflict"
    assert cognition_view.compute_dimension_status(0, 0, 0, 0, True) == "partial"


@pytest.mark.asyncio
async def test_build_cognition_view_empty_project(runtime_pg, seed_project, monkeypatch):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)

    async def _empty_stats(*_args, **_kwargs):
        return {"total": 0, "approved": 0, "by_type": {}, "by_freshness": {}}

    async def _none(*_args, **_kwargs):
        return None

    async def _empty_items(*_args, **_kwargs):
        return {"items": [], "total": 0}

    async def _empty_pending(*_args, **_kwargs):
        return {"batches": [], "total": 0, "summary": {"pending_total": 0}}

    async def _empty_changelog(*_args, **_kwargs):
        return {"items": [], "total": 0}

    monkeypatch.setattr(knowledge_proxy, "project_knowledge_stats", _empty_stats)
    monkeypatch.setattr(knowledge_proxy, "get_knowledge_profile", _none)
    monkeypatch.setattr(knowledge_proxy, "list_project_knowledge", _empty_items)
    monkeypatch.setattr(knowledge_proxy, "list_pending_batches", _empty_pending)
    monkeypatch.setattr(knowledge_proxy, "get_knowledge_changelog", _empty_changelog)

    async with factory() as session:
        view = await cognition_view.build_cognition_view(session, _user(), pid)

    assert view["project"]["id"] == pid
    assert view["scan"] is None
    assert view["profile"] is None
    assert [d["key"] for d in view["dimensions"]] == [
        "identity",
        "domain",
        "architecture",
        "technology",
        "data_integration",
        "governance",
        "runtime_evolution",
    ]
    assert all(d["status"] == "empty" for d in view["dimensions"])
    data_dim = next(d for d in view["dimensions"] if d["key"] == "data_integration")
    assert "unknown" in data_dim["signals"]
    assert view["sources"][0]["source_id"] == f"repo:{pid}"
    assert any(a["kind"] == "profile_missing" for a in view["attention"])
    assert view["recent_activity"] == []
    assert view["generated_at"]


@pytest.mark.asyncio
async def test_build_cognition_view_degrades_when_knowledge_unavailable(
    runtime_pg, seed_project, monkeypatch
):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("knowledge down")

    monkeypatch.setattr(knowledge_proxy, "project_knowledge_stats", _boom)
    monkeypatch.setattr(knowledge_proxy, "get_knowledge_profile", _boom)
    monkeypatch.setattr(knowledge_proxy, "list_project_knowledge", _boom)
    monkeypatch.setattr(knowledge_proxy, "list_pending_batches", _boom)
    monkeypatch.setattr(knowledge_proxy, "get_knowledge_changelog", _boom)

    async with factory() as session:
        view = await cognition_view.build_cognition_view(session, _user(), pid)

    assert view["profile"] is None
    assert len(view["dimensions"]) == 7
    assert view["warnings"]
    assert any("knowledge_stats unavailable" in w for w in view["warnings"])


@pytest.mark.asyncio
async def test_build_cognition_view_with_stats_and_items(
    runtime_pg, seed_project, monkeypatch
):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)

    async def _stats(*_args, **_kwargs):
        return {
            "total": 4,
            "approved": 4,
            "by_type": {"ProjectProfile": 1, "Glossary": 2, "Requirement": 1},
            "by_freshness": {"active": 3, "stale": 1},
            "stale_by_type": {"Glossary": 1},
            "conflicted_by_type": {},
            "module_stats": {
                "total": 0,
                "business_count": 0,
                "business_without_code_ref": 0,
                "business_with_code_ref": 0,
                "business_stale_count": 0,
                "business_conflicted_count": 0,
                "code_directory_count": 0,
            },
            "data_integration_count": 1,
            "pending_reviews": 2,
        }

    async def _profile(*_args, **_kwargs):
        return {"knowledge_id": "p1", "node_type": "ProjectProfile", "version": 1}

    async def _items(*_args, **_kwargs):
        return {
            "items": [
                {
                    "node_id": "g1",
                    "node_type": "Glossary",
                    "freshness": "stale",
                    "tags": ["data"],
                    "properties": {},
                    "source": {},
                }
            ],
            "total": 1,
        }

    async def _pending(*_args, **_kwargs):
        return {"summary": {"pending_total": 2}}

    async def _changelog(*_args, **_kwargs):
        return {
            "items": [
                {
                    "action": "update",
                    "actor": "u1",
                    "created_at": "2026-12-23T00:00:00+00:00",
                    "detail": {"node_type": "Glossary"},
                }
            ]
        }

    monkeypatch.setattr(knowledge_proxy, "project_knowledge_stats", _stats)
    monkeypatch.setattr(knowledge_proxy, "get_knowledge_profile", _profile)
    monkeypatch.setattr(knowledge_proxy, "list_project_knowledge", _items)
    monkeypatch.setattr(knowledge_proxy, "list_pending_batches", _pending)
    monkeypatch.setattr(knowledge_proxy, "get_knowledge_changelog", _changelog)

    async with factory() as session:
        view = await cognition_view.build_cognition_view(session, _user(), pid)

    dims = {d["key"]: d for d in view["dimensions"]}
    assert dims["identity"]["item_count"] == 4
    assert dims["identity"]["status"] == "stale"
    assert dims["governance"]["status"] == "empty"
    assert dims["data_integration"]["item_count"] == 1
    assert dims["data_integration"]["status"] == "ready"
    assert any(a["kind"] == "pending_reviews" for a in view["attention"])
    assert any(a["kind"] == "stale_knowledge" for a in view["attention"])
    assert view["recent_activity"][0]["kind"] == "knowledge_update"


@pytest.mark.asyncio
async def test_attention_rules_module_without_code_ref_and_scan_older_than_index(
    runtime_pg, seed_project, monkeypatch
):
    from datetime import UTC, datetime

    from sqlalchemy import update

    from reqradar.kernel.models import Project

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    async with factory() as session:
        await session.execute(
            update(Project)
            .where(Project.id == __import__("uuid").UUID(pid))
            .values(
                indexed_at=datetime(2026, 12, 23, 12, 0, tzinfo=UTC),
                indexed_revision="rev-new",
                profile_data={
                    "schema_version": 2,
                    "scan_meta": {"scanned_at": "2026-12-23T08:00:00+00:00"},
                    "name": "demo",
                },
            )
        )
        await session.commit()

    async def _stats(*_args, **_kwargs):
        return {
            "approved": 1,
            "total": 1,
            "by_type": {"ModuleProfile": 1},
            "by_freshness": {"active": 1},
            "stale_by_type": {},
            "conflicted_by_type": {},
            "module_stats": {
                "total": 1,
                "business_count": 1,
                "business_without_code_ref": 1,
                "business_with_code_ref": 0,
                "business_stale_count": 0,
                "business_conflicted_count": 0,
                "code_directory_count": 0,
            },
            "data_integration_count": 0,
            "pending_reviews": 0,
        }

    async def _profile(*_args, **_kwargs):
        return {"node_id": "p1"}

    async def _items(*_args, **_kwargs):
        return {
            "items": [
                {
                    "node_id": "m1",
                    "node_type": "ModuleProfile",
                    "freshness": "active",
                    "properties": {"module_name": "auth", "module_kind": "business"},
                    "source": {},
                    "tags": [],
                }
            ],
            "total": 1,
        }

    async def _pending(*_args, **_kwargs):
        return {"summary": {"pending_total": 0}}

    async def _changelog(*_args, **_kwargs):
        return {"items": []}

    monkeypatch.setattr(knowledge_proxy, "project_knowledge_stats", _stats)
    monkeypatch.setattr(knowledge_proxy, "get_knowledge_profile", _profile)
    monkeypatch.setattr(knowledge_proxy, "list_project_knowledge", _items)
    monkeypatch.setattr(knowledge_proxy, "list_pending_batches", _pending)
    monkeypatch.setattr(knowledge_proxy, "get_knowledge_changelog", _changelog)

    async with factory() as session:
        view = await cognition_view.build_cognition_view(session, _user(), pid)
    kinds = {a["kind"] for a in view["attention"]}
    assert "module_without_code_ref" in kinds
    assert "scan_older_than_index" in kinds


@pytest.mark.asyncio
async def test_build_cognition_view_uses_exact_extended_stats_not_first_page(
    runtime_pg, seed_project, monkeypatch
):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)

    async def _stats(*_args, **_kwargs):
        return {
            "total": 314,
            "approved": 314,
            "by_type": {
                "Glossary": 150,
                "Constraint": 50,
                "ModuleProfile": 50,
                "Requirement": 5,
                "Skill": 59,
            },
            "by_freshness": {"active": 259, "stale": 50, "conflicted": 5},
            "stale_by_type": {"Glossary": 30, "ModuleProfile": 20},
            "conflicted_by_type": {"Glossary": 5},
            "module_stats": {
                "total": 50,
                "business_count": 30,
                "business_without_code_ref": 7,
                "business_with_code_ref": 23,
                "business_stale_count": 5,
                "business_conflicted_count": 0,
                "code_directory_count": 20,
            },
            "data_integration_count": 12,
            "pending_reviews": 3,
        }

    async def _profile(*_args, **_kwargs):
        return {"node_id": "p1"}

    async def _items(*_args, **kwargs):
        # 仅用于 key_items；指标不得再依赖该列表
        assert kwargs.get("limit") == 12
        return {
            "items": [
                {
                    "node_id": "g1",
                    "node_type": "Glossary",
                    "title": "术语",
                    "freshness": "active",
                }
            ],
            "total": 1,
        }

    async def _changelog(*_args, **_kwargs):
        return {"items": []}

    monkeypatch.setattr(knowledge_proxy, "project_knowledge_stats", _stats)
    monkeypatch.setattr(knowledge_proxy, "get_knowledge_profile", _profile)
    monkeypatch.setattr(knowledge_proxy, "list_project_knowledge", _items)
    monkeypatch.setattr(knowledge_proxy, "get_knowledge_changelog", _changelog)

    async with factory() as session:
        view = await cognition_view.build_cognition_view(session, _user(), pid)

    dims = {d["key"]: d for d in view["dimensions"]}
    assert dims["identity"]["item_count"] == 155
    # conflict 优先于 stale：Glossary 有 5 条 conflicted
    assert dims["identity"]["status"] == "conflict"
    assert dims["identity"]["stale_count"] == 30
    assert dims["domain"]["item_count"] == 235
    assert dims["domain"]["status"] == "conflict"
    assert dims["domain"]["stale_count"] == 35
    assert dims["architecture"]["item_count"] == 30
    assert dims["architecture"]["stale_count"] == 5
    assert dims["architecture"]["module_without_code_ref"] == 7
    assert dims["data_integration"]["item_count"] == 12
    assert dims["data_integration"]["status"] == "ready"
    assert view["knowledge_total"] == 314
    assert view["pending_reviews"] == 3
    assert view["key_items"][0]["node_id"] == "g1"
    attention_kinds = {a["kind"] for a in view["attention"]}
    assert {"pending_reviews", "stale_knowledge", "conflicts", "module_without_code_ref"} <= attention_kinds


@pytest.mark.asyncio
async def test_build_cognition_view_stale_status_without_breakdown_does_not_fabricate_count(
    runtime_pg, seed_project, monkeypatch
):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)

    async def _stats(*_args, **_kwargs):
        return {
            "approved": 2,
            "total": 2,
            "by_type": {"Glossary": 2},
            "by_freshness": {"active": 1, "stale": 1},
            # 旧服务无 stale_by_type 明细
            "pending_reviews": 0,
        }

    async def _none(*_args, **_kwargs):
        return None

    async def _empty_items(*_args, **_kwargs):
        return {"items": [], "total": 0}

    async def _empty_changelog(*_args, **_kwargs):
        return {"items": []}

    monkeypatch.setattr(knowledge_proxy, "project_knowledge_stats", _stats)
    monkeypatch.setattr(knowledge_proxy, "get_knowledge_profile", _none)
    monkeypatch.setattr(knowledge_proxy, "list_project_knowledge", _empty_items)
    monkeypatch.setattr(knowledge_proxy, "get_knowledge_changelog", _empty_changelog)

    async with factory() as session:
        view = await cognition_view.build_cognition_view(session, _user(), pid)

    identity = next(d for d in view["dimensions"] if d["key"] == "identity")
    assert identity["status"] == "stale"
    assert identity["stale_count"] == 0
    assert view["attention"]
    assert any(a["kind"] == "stale_knowledge" for a in view["attention"])


@pytest.mark.asyncio
async def test_build_portfolio_combines_batch_data(runtime_pg, seed_project, monkeypatch):
    factory = runtime_pg["async_factory"]
    pid1 = await seed_project(factory, name="Ready Project")
    pid2 = await seed_project(factory, name="Empty Project")

    empty_module_stats = {
        "total": 0,
        "business_count": 0,
        "business_without_code_ref": 0,
        "business_with_code_ref": 0,
        "business_stale_count": 0,
        "business_conflicted_count": 0,
        "code_directory_count": 0,
    }

    async def _stats_batch(_user, project_ids):
        return {
            pid1: {
                "approved": 3,
                "total": 3,
                "by_type": {"ProjectProfile": 1, "Glossary": 1, "Requirement": 1},
                "by_freshness": {"active": 3},
                "stale_by_type": {},
                "conflicted_by_type": {},
                "module_stats": empty_module_stats,
                "data_integration_count": 0,
                "pending_reviews": 0,
            },
            pid2: {
                "approved": 0,
                "total": 0,
                "by_type": {},
                "by_freshness": {},
                "stale_by_type": {},
                "conflicted_by_type": {},
                "module_stats": empty_module_stats,
                "data_integration_count": 0,
                "pending_reviews": 0,
            },
        }

    async def _profiles(_user, project_ids):
        return {pid1: {"node_id": "p1", "version": 1, "title": "profile"}, pid2: None}

    monkeypatch.setattr(knowledge_proxy, "projects_knowledge_stats", _stats_batch)
    monkeypatch.setattr(knowledge_proxy, "get_profiles_batch", _profiles)

    scoped_user = {
        **_user(),
        "project_roles": {pid1: "pm", pid2: "pm"},
        "project_scope": [pid1, pid2],
    }
    async with factory() as session:
        portfolio = await cognition_view.build_portfolio(session, scoped_user)

    assert portfolio["total"] == 2
    assert set(portfolio["summary"]) == {
        "total",
        "ready",
        "attention_required",
        "indexing",
        "no_cognition",
    }
    by_id = {item["id"]: item for item in portfolio["items"]}
    assert by_id[pid1]["cognition"]["profile_present"] is True
    assert by_id[pid1]["cognition"]["knowledge_total"] == 3
    assert by_id[pid1]["cognition"]["dimensions_ready"] >= 3
    assert by_id[pid2]["cognition"]["profile_present"] is False
    assert by_id[pid2]["cognition"]["status"] == "no_cognition"
    assert portfolio["summary"]["no_cognition"] == 1
    assert portfolio["summary"]["attention_required"] == 0
    assert sum(
        portfolio["summary"][key]
        for key in ("ready", "attention_required", "indexing", "no_cognition")
    ) == portfolio["summary"]["total"]


@pytest.mark.asyncio
async def test_portfolio_marks_sparse_profile_as_attention(runtime_pg, seed_project, monkeypatch):
    """仅 2/7 维度就绪的非代码项目不应判为 ready。"""
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="只有画像的客服项目")

    async def _stats_batch(_user, project_ids):
        return {
            pid: {
                "approved": 1,
                "total": 1,
                "by_type": {"ProjectProfile": 1},
                "by_freshness": {"active": 1},
                "stale_by_type": {},
                "conflicted_by_type": {},
                "module_stats": {
                    "total": 0,
                    "business_count": 0,
                    "business_without_code_ref": 0,
                    "business_with_code_ref": 0,
                    "business_stale_count": 0,
                    "business_conflicted_count": 0,
                    "code_directory_count": 0,
                },
                "data_integration_count": 0,
                "pending_reviews": 0,
            }
        }

    async def _profiles(_user, project_ids):
        return {pid: {"node_id": "p1", "version": 1, "title": "profile"}}

    monkeypatch.setattr(knowledge_proxy, "projects_knowledge_stats", _stats_batch)
    monkeypatch.setattr(knowledge_proxy, "get_profiles_batch", _profiles)
    scoped_user = {
        **_user(),
        "project_roles": {pid: "pm"},
        "project_scope": [pid],
    }
    async with factory() as session:
        portfolio = await cognition_view.build_portfolio(session, scoped_user)

    item = portfolio["items"][0]
    assert item["cognition"]["status"] == "attention"
    assert item["cognition"]["dimensions_ready"] == 2
    assert any(a["kind"] == "dimensions_incomplete" for a in item["attention"])
    assert portfolio["summary"]["ready"] == 0
    assert portfolio["summary"]["attention_required"] == 1
    assert portfolio["summary"]["no_cognition"] == 0
    assert sum(
        portfolio["summary"][key]
        for key in ("ready", "attention_required", "indexing", "no_cognition")
    ) == portfolio["summary"]["total"]


@pytest.mark.asyncio
async def test_build_portfolio_summary_covers_all_projects_beyond_page(
    runtime_pg, seed_project, monkeypatch
):
    factory = runtime_pg["async_factory"]
    pid1 = await seed_project(factory, name="Ready")
    pid2 = await seed_project(factory, name="Attention")
    pid3 = await seed_project(factory, name="Empty")
    module_stats = {
        "total": 1,
        "business_count": 1,
        "business_without_code_ref": 0,
        "business_with_code_ref": 1,
        "business_stale_count": 0,
        "business_conflicted_count": 0,
        "code_directory_count": 0,
    }

    async def _stats_batch(_user, project_ids):
        assert set(project_ids) == {pid1, pid2, pid3}
        return {
            pid1: {
                "approved": 1,
                "total": 1,
                "by_type": {"Requirement": 1},
                "by_freshness": {"active": 1},
                "stale_by_type": {},
                "conflicted_by_type": {},
                "module_stats": module_stats,
                "data_integration_count": 0,
                "pending_reviews": 0,
            },
            pid2: {
                "approved": 1,
                "total": 1,
                "by_type": {"ModuleProfile": 1},
                "by_freshness": {"active": 1},
                "stale_by_type": {},
                "conflicted_by_type": {},
                "module_stats": {
                    **module_stats,
                    "business_without_code_ref": 1,
                    "business_with_code_ref": 0,
                },
                "data_integration_count": 0,
                "pending_reviews": 1,
            },
            pid3: {
                "approved": 0,
                "total": 0,
                "by_type": {},
                "by_freshness": {},
                "stale_by_type": {},
                "conflicted_by_type": {},
                "module_stats": module_stats,
                "data_integration_count": 0,
                "pending_reviews": 0,
            },
        }

    async def _profiles(_user, project_ids):
        assert set(project_ids) == {pid1, pid2, pid3}
        return {
            pid1: {"node_id": "p1", "version": 1, "title": "profile"},
            pid2: {"node_id": "p2", "version": 1, "title": "profile"},
            pid3: None,
        }

    async def _unexpected_pending(*_args, **_kwargs):
        raise AssertionError("portfolio should not do per-project pending N+1 calls")

    monkeypatch.setattr(knowledge_proxy, "projects_knowledge_stats", _stats_batch)
    monkeypatch.setattr(knowledge_proxy, "get_profiles_batch", _profiles)
    monkeypatch.setattr(knowledge_proxy, "list_pending_batches", _unexpected_pending)

    scoped_user = {
        **_user(),
        "project_roles": {pid1: "pm", pid2: "pm", pid3: "pm"},
        "project_scope": [pid1, pid2, pid3],
    }
    async with factory() as session:
        page = await cognition_view.build_portfolio(session, scoped_user, limit=1, offset=0)

    assert page["total"] == 3
    assert len(page["items"]) == 1
    assert page["summary"] == {
        "total": 3,
        "ready": 1,
        "attention_required": 1,
        "indexing": 0,
        "no_cognition": 1,
    }
    assert sum(
        page["summary"][key]
        for key in ("ready", "attention_required", "indexing", "no_cognition")
    ) == page["summary"]["total"]
