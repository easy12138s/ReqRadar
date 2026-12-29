"""T1.3 代码结构聚合查询单元测试（SQLite 内存 ORM）。"""

from __future__ import annotations

import uuid

import pytest

from reqradar.kernel.models import CodeDependency, CodeModule
from services.api import code_links


async def _seed_code(factory, project_id: str):
    pid = uuid.UUID(project_id)
    m1 = CodeModule(
        id=uuid.uuid4(),
        project_id=pid,
        module_type="function",
        qualified_name="src.a.mod.run",
        short_name="run",
        file_path="src/a/mod.py",
        line_start=1,
        line_end=10,
        signature="def run()",
        is_stale=False,
    )
    m2 = CodeModule(
        id=uuid.uuid4(),
        project_id=pid,
        module_type="function",
        qualified_name="src.ab.mod.run",
        short_name="run",
        file_path="src/ab/mod.py",
        line_start=1,
        line_end=10,
        is_stale=False,
    )
    m3 = CodeModule(
        id=uuid.uuid4(),
        project_id=pid,
        module_type="class",
        qualified_name="src.a.stale.Old",
        short_name="Old",
        file_path="src/a/stale.py",
        line_start=1,
        line_end=5,
        is_stale=True,
    )
    m4 = CodeModule(
        id=uuid.uuid4(),
        project_id=pid,
        module_type="function",
        qualified_name="src.a2.other.run",
        short_name="run",
        file_path="src/a2/x.py",
        line_start=1,
        line_end=3,
        is_stale=False,
    )
    deps = [
        CodeDependency(
            id=uuid.uuid4(),
            project_id=pid,
            source_module_id=m1.id,
            target_module_id=m4.id,
            dep_type="import",
            is_stale=False,
        ),
        CodeDependency(
            id=uuid.uuid4(),
            project_id=pid,
            source_module_id=m2.id,
            target_module_id=m1.id,
            dep_type="call",
            is_stale=False,
        ),
        CodeDependency(
            id=uuid.uuid4(),
            project_id=pid,
            source_module_id=m1.id,
            target_module_id=m2.id,
            dep_type="import",
            is_stale=True,
        ),
    ]
    async with factory() as session:
        session.add_all([m1, m2, m3, m4])
        await session.flush()
        session.add_all(deps)
        await session.commit()
    return m1, m2, m3, m4


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["src/a", "src/a/", "./src/a", "src\\a"])
async def test_list_code_modules_prefix_boundary_and_stale_filter(
    runtime_pg, seed_project, prefix
):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    m1, _, _, _ = await _seed_code(factory, pid)

    async with factory() as session:
        result = await code_links.list_code_modules(session, pid, path_prefix=prefix)

    assert result["total"] == 1
    assert [item["id"] for item in result["items"]] == [str(m1.id)]
    assert result["items"][0]["file_path"] == "src/a/mod.py"
    assert set(result["items"][0]) == {
        "id",
        "module_type",
        "qualified_name",
        "short_name",
        "file_path",
        "line_start",
        "line_end",
        "signature",
    }


@pytest.mark.asyncio
async def test_list_code_modules_empty_prefix_returns_all_non_stale(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    await _seed_code(factory, pid)

    async with factory() as session:
        result = await code_links.list_code_modules(session, pid, path_prefix=None)
        assert result["total"] == 3
        assert len(result["items"]) == 3
        assert all(item["id"] for item in result["items"])

        empty = await code_links.list_code_modules(session, pid, path_prefix="")
        assert empty["total"] == 3

        page = await code_links.list_code_modules(session, pid, limit=1, offset=1)
        assert page["total"] == 3 and len(page["items"]) == 1

        filtered = await code_links.list_code_modules(session, pid, q="OTHER", limit=20)
        assert filtered["total"] == 1
        assert filtered["items"][0]["file_path"] == "src/a2/x.py"
        paged = await code_links.list_code_modules(session, pid, q="run", limit=1, offset=2)
        assert paged["total"] == 3
        assert len(paged["items"]) == 1


@pytest.mark.asyncio
async def test_module_code_view_aggregates_modules_and_edges(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    m1, m2, _, m4 = await _seed_code(factory, pid)
    module_node = {
        "node_id": "n-module",
        "source": {
            "code_refs": [
                {"source_id": f"repo:{pid}", "file_path": "src/a", "symbol_kind": "directory"}
            ]
        },
        "properties": {},
    }

    async with factory() as session:
        view = await code_links.module_code_view(session, pid, module_node)

    assert view["total"] == 1
    assert [item["id"] for item in view["items"]] == [str(m1.id)]
    assert view["code_modules"] == view["items"]
    assert view["prefixes"] == ["src/a"]
    edge_set = {
        (e["from_id"], e["to_id"], e["dep_type"]) for e in view["edges"]
    }
    assert edge_set == {
        (str(m1.id), str(m4.id), "import"),
        (str(m2.id), str(m1.id), "call"),
    }


@pytest.mark.asyncio
async def test_module_code_view_falls_back_to_legacy_paths(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    m1, _, _, _ = await _seed_code(factory, pid)
    module_node = {
        "node_id": "n-legacy",
        "source": {},
        "properties": {"paths": ["src/a"]},
    }

    async with factory() as session:
        view = await code_links.module_code_view(session, pid, module_node)

    assert [item["id"] for item in view["items"]] == [str(m1.id)]
    assert view["prefixes"] == ["src/a"]


@pytest.mark.asyncio
async def test_module_code_view_matches_legacy_absolute_file_paths(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    module_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            CodeModule(
                id=module_id,
                project_id=uuid.UUID(pid),
                module_type="class",
                qualified_name="services.order.order_service.OrderService",
                short_name="OrderService",
                file_path=(
                    f"/app/data/projects/{pid}/source/services/order/order_service.py"
                ),
                line_start=1,
                line_end=30,
                is_stale=False,
            )
        )
        await session.commit()
    module_node = {
        "node_id": "n-abs",
        "source": {
            "code_refs": [
                {
                    "source_id": f"repo:{pid}",
                    "file_path": "services/order/order_service.py",
                    "symbol_kind": "file",
                }
            ]
        },
        "properties": {},
    }
    async with factory() as session:
        view = await code_links.module_code_view(session, pid, module_node)
    assert [item["id"] for item in view["items"]] == [str(module_id)]


@pytest.mark.asyncio
async def test_module_code_view_without_refs_returns_empty(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    await _seed_code(factory, pid)
    async with factory() as session:
        view = await code_links.module_code_view(session, pid, {"properties": {}})
    assert view["items"] == []
    assert view["edges"] == []
    assert view["total"] == 0
