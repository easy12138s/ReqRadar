"""MCP 工具优化回归：影响面预算/分类、代码变更、上下文聚合、搜索与写入审批闭环。"""

from __future__ import annotations

import uuid

import httpx
import pytest

from reqradar.kernel.models import (
    Chunk,
    CodeDependency,
    CodeModule,
    RequirementCodeLink,
)
from services.integration.client import ServiceClient, ServiceClientError
from services.integration.mcp_audit import AuditLog
from services.integration.mcp_identity import (
    reset_mcp_context,
    set_mcp_context,
)
from services.integration.mcp_keys import KeyManager
from tests.unit.services.test_mcp_identity import (
    PROJECT_A,
    FakeServiceClient,
    _key,
)


class FakeMCP:
    def __init__(self) -> None:
        self.tools: dict[str, object] = {}

    def tool(self):
        def decorator(fn):
            self.tools[fn.__name__] = fn
            return fn

        return decorator


def _register(fake_client=None, db_factory=None):
    from services.integration.mcp_tools import register_tools

    mcp = FakeMCP()
    audit = AuditLog()
    client = fake_client or FakeServiceClient()
    register_tools(mcp, client, audit, KeyManager(), db_session_factory=db_factory)
    return mcp.tools, client, audit


def _context(project_id: str = PROJECT_A, scopes: list[str] | None = None, role: str = "dev"):
    key = _key(
        scopes=scopes or ["read", "write"],
        role=role,
        project_id=project_id,
    )
    return set_mcp_context(key, "req-opt")


def _requirement_node(project_id: str, node_id: str, **extra) -> dict:
    return {
        "node_id": node_id,
        "project_id": project_id,
        "type": "Requirement",
        "title": "限价助手需求",
        "content": "医保限价助手需要校验限价规则并回写金额",
        "requirement_key": "v2.20-限价助手:v1",
        "properties": {
            "priority": "P1",
            "module": "医保",
            "external_id": "08",
        },
        "source": {"origin": "import", "release_id": "16"},
        "status": "approved",
        "freshness": "active",
        "version": 1,
        **extra,
    }


@pytest.mark.asyncio
async def test_analyze_impact_scope_preserves_core_sections_and_separates_low_confidence(
    runtime_pg, seed_project, monkeypatch
):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="impact-budget")
    pid = uuid.UUID(project_id)
    req_id = uuid.uuid4()
    modules: list[CodeModule] = []
    async with factory() as session:
        for idx in range(15):
            modules.append(
                CodeModule(
                    id=uuid.uuid4(),
                    project_id=pid,
                    module_type="class",
                    qualified_name=f"billing.Service{idx:02d}",
                    short_name=f"Service{idx:02d}",
                    file_path=f"billing/service_{idx:02d}.py",
                    line_start=1,
                    line_end=50,
                    signature="def run(self): " + "x" * 80,
                )
            )
        session.add_all(modules)
        await session.flush()
        for idx, module in enumerate(modules[:3]):
            session.add(
                RequirementCodeLink(
                    project_id=pid,
                    requirement_node_id=req_id,
                    requirement_key="v2.20-限价助手:v1",
                    code_module_id=module.id,
                    link_type="rule_match",
                    confidence=0.9,
                    evidence=f"ModuleProfile 关联命中 {idx}",
                    evidence_json={"signal": "module_profile_related_requirements"},
                )
            )
        for idx, module in enumerate(modules[3:12], start=3):
            session.add(
                RequirementCodeLink(
                    project_id=pid,
                    requirement_node_id=req_id,
                    requirement_key="v2.20-限价助手:v1",
                    code_module_id=module.id,
                    link_type="annotation",
                    confidence=0.7,
                    evidence=f"需求文本标识符命中 {idx}",
                    evidence_json={"signal": "identifier_match"},
                )
            )
        session.add(
            RequirementCodeLink(
                project_id=pid,
                requirement_node_id=req_id,
                requirement_key="v2.20-限价助手:v1",
                code_module_id=modules[12].id,
                link_type="annotation",
                confidence=0.55,
                evidence="低置信度词面链接",
                evidence_json={},
            )
        )
        chunk = Chunk(
            id=uuid.uuid4(),
            project_id=pid,
            chunk_type="paragraph",
            content="需求 v2.20-限价助手:v1 片段：limitprice 计算",
            position=0,
        )
        session.add(chunk)
        await session.flush()
        session.add_all(
            [
                RequirementCodeLink(
                    project_id=pid,
                    chunk_id=chunk.id,
                    code_module_id=modules[13].id,
                    link_type="filename_match",
                    confidence=0.65,
                    evidence="需求片段命中代码标识符: limitprice",
                    evidence_json={},
                ),
                RequirementCodeLink(
                    project_id=pid,
                    chunk_id=chunk.id,
                    code_module_id=modules[14].id,
                    link_type="filename_match",
                    confidence=0.65,
                    evidence="需求片段命中代码标识符: list",
                    evidence_json={},
                ),
            ]
        )
        # 间接依赖 4 个模块
        indirect_modules = []
        for idx in range(4):
            indirect_modules.append(
                CodeModule(
                    id=uuid.uuid4(),
                    project_id=pid,
                    module_type="module",
                    qualified_name=f"billing.Indirect{idx}",
                    short_name=f"Indirect{idx}",
                    file_path=f"billing/indirect_{idx}.py",
                    line_start=1,
                    line_end=10,
                )
            )
        session.add_all(indirect_modules)
        await session.flush()
        for module in indirect_modules:
            session.add(
                CodeDependency(
                    project_id=pid,
                    source_module_id=modules[0].id,
                    target_module_id=module.id,
                    dep_type="import",
                )
            )
        await session.commit()
    class NodeClient(FakeServiceClient):
        async def get_knowledge_node(self, principal, node_id):
            return _requirement_node(project_id, str(node_id))

    tools, _, _ = _register(NodeClient(), db_factory=sync_factory)
    tokens = _context(project_id)
    try:
        monkeypatch.setenv("MCP_RESPONSE_BUDGET_CHARS", "16384")
        classified = await tools["analyze_impact_scope"](
            node_id=str(req_id), limit=30, detail_level="summary"
        )
        assert classified["direct_code"]
        assert all(
            item["classification"] in {"confirmed", "derived"}
            for item in classified["direct_code"]
        )
        assert all(
            item["classification"] != "confirmed"
            for item in classified["direct_code"]
            if item["confidence"] < 0.85
        )
        assert classified["low_confidence_code"]
        assert any(item.get("legacy") for item in classified["low_confidence_code"])
        low_modules = {
            item["code_module_id"] for item in classified["low_confidence_code"]
        }
        assert str(modules[12].id) in low_modules
        assert str(modules[13].id) in low_modules
        # 通用标识符 list 产生的 legacy 链接被过滤
        assert str(modules[14].id) not in low_modules
        assert classified["summary"]["low_confidence_code"] == len(
            classified["low_confidence_code"]
        )
        assert classified["summary"]["direct_code"] == len(classified["direct_code"])
        assert classified["evidence_refs"] is not None
        assert classified["retrieval_timing_ms"]["code_impact"] >= 0

        monkeypatch.setenv("MCP_RESPONSE_BUDGET_CHARS", "4096")
        result = await tools["analyze_impact_scope"](
            node_id=str(req_id), limit=30, detail_level="summary"
        )
    finally:
        reset_mcp_context(tokens)

    assert result["direct_code"]
    assert result["budget_truncated"] is True
    assert result["section_counts"]["direct_code"]["returned"] == len(result["direct_code"])
    assert result["summary"]["direct_code"] == len(result["direct_code"])
    assert result["summary"]["indirect_code"] == len(result["indirect_code"])
    assert result["summary"]["direct_code"] == result["section_counts"]["direct_code"]["returned"]
    assert result["omitted_sections"]
    assert result["budget_used"]["chars"] <= 4096
    assert result["evidence_refs"] is not None
    warnings = " ".join(str(w) for w in result.get("warnings") or [])
    assert "response_budget_truncated" in warnings


@pytest.mark.asyncio
async def test_analyze_impact_scope_supports_changed_files_code_change_mode(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="impact-changed-files")
    pid = uuid.UUID(project_id)
    req_uuid = uuid.uuid4()
    async with factory() as session:
        service = CodeModule(
            id=uuid.uuid4(),
            project_id=pid,
            module_type="class",
            qualified_name="billing.LimitPriceService",
            short_name="LimitPriceService",
            file_path="repo/billing/limit_service.py",
            line_start=1,
            line_end=80,
        )
        rule = CodeModule(
            id=uuid.uuid4(),
            project_id=pid,
            module_type="class",
            qualified_name="billing.LimitRuleSerializer",
            short_name="LimitRuleSerializer",
            file_path="repo/billing/limit_rule.py",
            line_start=1,
            line_end=30,
        )
        same_name_other_dir = CodeModule(
            id=uuid.uuid4(),
            project_id=pid,
            module_type="class",
            qualified_name="legacy.LimitPriceService",
            short_name="LimitPriceService",
            file_path="legacy/limit_service.py",
            line_start=1,
            line_end=30,
        )
        session.add_all([service, rule, same_name_other_dir])
        await session.flush()
        session.add(
            CodeDependency(
                project_id=pid,
                source_module_id=service.id,
                target_module_id=rule.id,
                dep_type="call",
            )
        )
        session.add(
            RequirementCodeLink(
                project_id=pid,
                requirement_node_id=req_uuid,
                requirement_key="REQ-LIMIT:v1",
                code_module_id=service.id,
                link_type="rule_match",
                confidence=0.9,
                evidence="ModuleProfile related_requirements 命中",
                evidence_json={"signal": "module_profile_related_requirements"},
            )
        )
        await session.commit()
    tools, _, _ = _register(FakeServiceClient(), db_factory=sync_factory)
    tokens = _context(project_id)
    try:
        result = await tools["analyze_impact_scope"](
            changed_files=["billing/limit_service.py"], depth=1, detail_level="summary"
        )
    finally:
        reset_mcp_context(tokens)
    assert result["mode"] == "code_change"
    assert result["seed"] is None
    assert result["seed_source"] == "changed_files"
    assert result["changed_files"] == ["billing/limit_service.py"]
    assert result["direct_code"][0]["qualified_name"] == "billing.LimitPriceService"
    assert result["direct_code"][0]["relation"] == "changed_file_path_match"
    assert result["direct_code"][0]["classification"] == "confirmed"
    # 同名不同目录文件不能被 confirmed 误匹配
    assert all(
        item["qualified_name"] != "legacy.LimitPriceService"
        for item in result["direct_code"]
    )
    assert result["indirect_code"][0]["qualified_name"] == "billing.LimitRuleSerializer"
    assert result["direct_requirements"][0]["requirement_key"] == "REQ-LIMIT:v1"
    assert result["direct_requirements"][0]["module_impact"] == "direct"
    assert result["summary"]["direct_code"] == 1
    assert result["summary"]["direct_requirements"] == 1


@pytest.mark.asyncio
async def test_get_knowledge_context_includes_requirement_code_links(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="context-code-links")
    pid = uuid.UUID(project_id)
    node_uuid = uuid.uuid4()
    module_id = uuid.uuid4()
    from sqlalchemy import update as sa_update

    from reqradar.kernel.models import Project

    async with factory() as session:
        await session.execute(
            sa_update(Project)
            .where(Project.id == pid)
            .values(
                index_metadata={
                    "source_revisions": {f"repo:{project_id}:main": "abc123"}
                }
            )
        )
        session.add(
            CodeModule(
                id=module_id,
                project_id=pid,
                module_type="class",
                qualified_name="billing.LimitPriceService",
                short_name="LimitPriceService",
                file_path="billing/limit_service.py",
                line_start=10,
                line_end=80,
            )
        )
        session.add(
            RequirementCodeLink(
                project_id=pid,
                requirement_node_id=node_uuid,
                requirement_key="v2.20-限价助手:v1",
                code_module_id=module_id,
                link_type="rule_match",
                confidence=0.9,
                evidence="ModuleProfile 关联命中",
                evidence_json={"signal": "module_profile_related_requirements"},
            )
        )
        await session.commit()

    class ContextClient(FakeServiceClient):
        async def get_knowledge_node(self, principal, node_id):
            return _requirement_node(project_id, str(node_id))

        async def graph_traverse(self, principal, **kwargs):
            return {"items": [], "total": 0, "truncated": False}

        async def get_project_cognition(
            self, principal, project_id, *, level="summary", dimension=None
        ):
            data = await super().get_project_cognition(
                principal, project_id, level=level, dimension=dimension
            )
            data = dict(data)
            data["source_revisions"] = {f"repo:{project_id}:main": "abc123"}
            return data

    tools, _, _ = _register(ContextClient(), db_factory=sync_factory)
    tokens = _context(project_id)
    try:
        result = await tools["get_knowledge_context"](node_id=str(node_uuid), limit=5)
    finally:
        reset_mcp_context(tokens)
    assert result["items"]
    first = result["items"][0]
    assert first["node_type"] == "CodeModule"
    assert first["link_type"] == "rule_match"
    assert first["confidence"] == 0.9
    assert first["classification"] == "confirmed"
    assert first["file_path"] == "billing/limit_service.py"
    assert "ModuleProfile" in first["evidence"]
    assert result["groups"]["CodeModule"] == 1
    assert result["code_links"]["total"] == 1
    assert result["code_links"]["returned"] == 1
    assert result["source_revisions"] == {f"repo:{project_id}:main": "abc123"}
    assert result["budget_used"]["budget_chars"] > 0
    assert result["evidence_refs"]
    assert result["retrieval_timing_ms"]


@pytest.mark.asyncio
async def test_get_task_context_keeps_requirements_and_skips_empty_types(
    monkeypatch,
):
    from services.integration import mcp_project_data

    class TaskClient(FakeServiceClient):
        async def get_project_cognition(
            self, principal, project_id, *, level="summary", dimension=None
        ):
            data = await super().get_project_cognition(
                principal, project_id, level=level, dimension=dimension
            )
            data = dict(data)
            data["by_type"] = {"Requirement": 5, "Glossary": 1}
            return data

        async def query_knowledge(self, project_id, query, **kwargs):
            types = kwargs.get("knowledge_types") or []
            self.calls.append(("query", project_id, types, kwargs))
            if types == ["Requirement"]:
                return {
                    "fused": [
                        {
                            "node_id": f"req-{idx}",
                            "node_type": "Requirement",
                            "title": f"限价需求 {idx}",
                            "content": "需求正文" * 120,
                            "requirement_key": f"REQ-{idx}:v1",
                            "properties": {"priority": "P1", "module": "医保"},
                            "status": "approved",
                            "freshness": "active",
                        }
                        for idx in range(5)
                    ]
                }
            raise AssertionError(f"不应查询空类型或未存在类型: {types}")

    def fake_search(factory, project_id, query, *, limit=10, include_dependencies=True):
        return {
            "items": [
                {
                    "code_module_id": f"m-{idx}",
                    "module_type": "class",
                    "qualified_name": f"billing.Service{idx}",
                    "short_name": f"Service{idx}",
                    "file_path": f"repo/billing/service_{idx}.py",
                    "line_start": 1,
                    "line_end": 20,
                    "signature": "def run()" + "x" * 300,
                    "docstring": "说明" * 100,
                    "score": 10.0,
                    "dependencies": [
                        {
                            "direction": "outgoing",
                            "dep_type": "call",
                            "qualified_name": f"billing.Dep{idx}_{d}",
                            "file_path": f"repo/billing/dep_{idx}_{d}.py",
                        }
                        for d in range(4)
                    ],
                }
                for idx in range(10)
            ],
            "query_terms": ["限价"],
            "candidate_count": 10,
            "truncated": False,
            "dependencies_truncated": False,
        }

    monkeypatch.setattr(mcp_project_data, "search_code_modules", fake_search)
    client = TaskClient()
    tools, _, _ = _register(client, db_factory=object())
    tokens = _context()
    try:
        result = await tools["get_task_context"](
            task="医保限价助手实现", budget_tokens=1000, detail_level="standard"
        )
        fast = await tools["get_task_context"](
            task="医保限价助手实现", budget_tokens=4000, detail_level="summary", fast_mode=True
        )
        fast_with_modules = await tools["get_task_context"](
            task="医保限价助手实现",
            modules=["医保"],
            budget_tokens=4000,
            detail_level="summary",
            fast_mode=True,
        )
    finally:
        reset_mcp_context(tokens)
    queried_types = [call[2] for call in client.calls if call[0] == "query"]
    assert all(types == ["Requirement"] for types in queried_types)
    assert len(result["requirements"]) >= 3
    assert result["section_counts"]["requirements"]["total"] == 5
    assert result["budget_truncated"] is True
    assert result["budget_used"]["chars"] <= 4000
    omitted = set(result.get("budget_omitted_keys") or [])
    assert omitted & {"code_modules", "code_modules.dependencies"}
    assert result["omitted_sections"]
    assert result["sections_unavailable"]["design_intents"] == "no_nodes_of_type"
    assert result["sections_unavailable"]["rules"] == "no_nodes_of_type"
    assert result["retrieval_timing_ms"]["requirements"] >= 0
    assert result["evidence_refs"] is not None
    assert fast["fast_mode"] is True
    assert fast["sections_unavailable"]["design_intents"] == "fast_mode"
    assert fast["sections_unavailable"]["modules"] == "fast_mode"
    assert fast_with_modules["sections_unavailable"]["modules"] == "fast_mode"
    assert fast_with_modules["modules"] == []
    assert "module:医保" in fast_with_modules["unknown"]


@pytest.mark.asyncio
async def test_get_task_context_attaches_requirement_code_links(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="task-code-links")
    pid = uuid.UUID(project_id)
    module_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            CodeModule(
                id=module_id,
                project_id=pid,
                module_type="class",
                qualified_name="billing.LimitPriceService",
                short_name="LimitPriceService",
                file_path="billing/limit_service.py",
                line_start=1,
                line_end=80,
            )
        )
        session.add(
            RequirementCodeLink(
                project_id=pid,
                requirement_key="REQ-0:v1",
                code_module_id=module_id,
                link_type="annotation",
                confidence=0.7,
                evidence="需求文本标识符命中",
                evidence_json={"signal": "identifier_match"},
            )
        )
        await session.commit()

    class TaskRequirementClient(FakeServiceClient):
        async def get_project_cognition(
            self, principal, project_id, *, level="summary", dimension=None
        ):
            data = await super().get_project_cognition(
                principal, project_id, level=level, dimension=dimension
            )
            data = dict(data)
            data["by_type"] = {"Requirement": 1}
            return data

        async def query_knowledge(self, project_id, query, **kwargs):
            types = kwargs.get("knowledge_types") or []
            self.calls.append(("query", project_id, types, kwargs))
            if types == ["Requirement"]:
                return {
                    "fused": [
                        {
                            "node_id": str(uuid.uuid4()),
                            "node_type": "Requirement",
                            "title": "限价助手",
                            "content": "限价助手需要校验限价规则",
                            "requirement_key": "REQ-0:v1",
                            "properties": {"priority": "P1", "module": "医保"},
                            "source": "fused",
                            "node_source": {
                                "origin": "import",
                                "doc_ref": {
                                    "raw_context_id": "ctx-x",
                                    "content_hash": "hash-x",
                                    "section_path": "2.1 限价",
                                },
                            },
                            "status": "approved",
                            "freshness": "active",
                        }
                    ]
                }
            return {"fused": []}

    tools, _, _ = _register(TaskRequirementClient(), db_factory=sync_factory)
    tokens = _context(project_id)
    try:
        result = await tools["get_task_context"](
            task="医保限价助手实现", budget_tokens=4000, detail_level="summary"
        )
    finally:
        reset_mcp_context(tokens)
    assert result["requirements"]
    requirement = result["requirements"][0]
    links = requirement["code_links"]
    assert links[0]["code_module_id"] == str(module_id)
    assert links[0]["file_path"] == "billing/limit_service.py"
    assert links[0]["link_type"] == "annotation"
    assert links[0]["confidence"] == 0.7
    # node_source 保留真实节点来源与文档证据，不因检索 source=回调引擎名而丢失
    assert requirement["retrieval_source"] == "fused"
    assert requirement["evidence"][0]["content_hash"] == "hash-x"
    assert any(
        ref.get("kind") == "requirement_code_link"
        for ref in (result.get("evidence_refs") or [])
    )
    assert any(
        ref.get("content_hash") == "hash-x"
        for ref in (result.get("evidence_refs") or [])
    )


@pytest.mark.asyncio
async def test_get_module_context_missing_profiles_is_fast_with_readiness(monkeypatch):
    from services.integration import mcp_project_data

    class EmptyModuleClient(FakeServiceClient):
        async def list_knowledge(self, principal, project_id, *, params=None):
            self.calls.append(("list", project_id, params, principal))
            return {"items": [], "total": 0}

        async def query_knowledge(self, project_id, query, **kwargs):
            raise AssertionError("无 ModuleProfile 时不应走语义检索")

    def fake_search(factory, project_id, query, *, limit=10, include_dependencies=True):
        return {
            "items": [
                {
                    "code_module_id": "m-1",
                    "qualified_name": "billing.LimitPriceService",
                    "short_name": "LimitPriceService",
                    "file_path": "billing/limit_service.py",
                    "score": 5.0,
                }
            ]
        }

    monkeypatch.setattr(mcp_project_data, "search_code_modules", fake_search)
    client = EmptyModuleClient()
    tools, _, _ = _register(client, db_factory=object())
    tokens = _context()
    try:
        result = await tools["get_module_context"](module="医保限价")
    finally:
        reset_mcp_context(tokens)
    assert result["found"] is False
    assert result["readiness"]["ready"] is False
    assert result["readiness"]["module_profiles"] == 0
    assert "module_profiles_unavailable" in result["warnings"]
    assert result["fallback_code_modules"][0]["qualified_name"] == "billing.LimitPriceService"
    assert all(call[0] != "query" for call in client.calls)
    assert result["source_revisions"] == {}
    assert result["retrieval_timing_ms"]["total"] >= 0


@pytest.mark.asyncio
async def test_search_knowledge_full_content_and_truncation_semantics():
    full_content = "限价助手完整正文" * 400

    class ContentClient(FakeServiceClient):
        async def query_knowledge(self, project_id, query, **kwargs):
            self.calls.append(("query", project_id, kwargs))
            include_full = bool(kwargs.get("include_full_content"))
            return {
                "fused": [
                    {
                        "node_id": "n-1",
                        "node_type": "Requirement",
                        "title": "限价助手",
                        "content": full_content if include_full else full_content[:200] + "...",
                        "content_truncated": not include_full,
                        "score": 0.9,
                        "rank_score": 0.9,
                        "score_kind": "vector",
                        "rank_score_kind": "rrf",
                        "source": "fused",
                        "node_source": {
                            "origin": "import",
                            "evidence": [
                                {
                                    "evidence_id": f"ev-{idx}",
                                    "kind": "session_evidence",
                                    "source_uri": "billing/limit.py",
                                    "excerpt": "限价证据",
                                    "content_hash": "evidence-hash",
                                    "raw_context_id": "ctx-evidence",
                                }
                                for idx in range(5)
                            ],
                            "code_refs": [
                                {
                                    "file_path": f"billing/limit_{idx}.py",
                                    "qualified_name": "LimitPriceService",
                                }
                                for idx in range(5)
                            ],
                        },
                    }
                ],
                "truncated": True,
                "candidates_total": 42,
                "timing_ms": {"hybrid_total": 10.0, "rerank": 3.0},
            }

    client = ContentClient()
    tools, _, _ = _register(client)
    tokens = _context()
    try:
        full = await tools["search_knowledge"](
            query="限价助手", preset="requirements", top_k=2, detail_level="full"
        )
        standard = await tools["search_knowledge"](
            query="限价助手", preset="requirements", top_k=2, detail_level="standard"
        )
        summary = await tools["search_knowledge"](
            query="限价助手", preset="requirements", top_k=2, detail_level="summary"
        )
    finally:
        reset_mcp_context(tokens)
    assert client.calls[0][2]["include_full_content"] is True
    assert client.calls[2][2]["include_full_content"] is False
    assert full["items"][0]["content"] == full_content
    assert full["content_truncated"] is False
    assert full.get("truncated") is not True
    assert full["candidates_truncated"] is True
    assert full["retrieval_timing_ms"]["hybrid_total"] == 10.0
    assert standard["content_truncated"] is True
    assert standard.get("truncated") is True
    assert standard["items"][0]["content_truncated"] is True
    assert "content" not in summary["items"][0]
    assert summary["content_truncated"] is False
    assert summary.get("truncated") is not True
    assert summary["candidates_truncated"] is True
    # summary 控制引用膨胀但仍保留可追溯字段；node_source 不因检索 source 覆盖丢失
    assert len(summary["items"][0]["evidence"]) == 1
    assert summary["items"][0]["evidence"][0]["content_hash"] == "evidence-hash"
    assert summary["items"][0]["evidence"][0]["raw_context_id"] == "ctx-evidence"
    assert len(summary["items"][0]["code_refs"]) == 2
    assert summary["items"][0]["retrieval_source"] == "fused"
    assert full["items"][0]["source"]["origin"] == "import"


@pytest.mark.asyncio
async def test_propose_and_update_knowledge_support_structured_source_and_closure():
    client = FakeServiceClient()
    tools, _, _ = _register(client)
    tokens = _context()
    try:
        result = await tools["propose_knowledge"](
            operation_id="op-source-1",
            entity_type="CodeSnippet",
            title="限价计算",
            content="def calc(): ...",
            properties={"name": "calc", "type": "function", "responsibility": "限价", "file_path": "billing/limit.py"},
            file_path="billing/limit.py",
            source={
                "code_ref": {
                    "source_id": f"repo:{PROJECT_A}:main",
                    "repo_revision": "abc123",
                    "file_path": "billing/limit.py",
                    "qualified_name": "calc",
                    "symbol_kind": "function",
                    "line_start": 1,
                    "line_end": 20,
                },
                "doc_refs": [
                    {"raw_context_id": "ctx-1", "content_hash": "hash-1", "section_path": "2.1 限价"}
                ],
                "evidence": [
                    {
                        "evidence_id": "ev-1",
                        "kind": "session_evidence",
                        "source_uri": "billing/limit.py",
                        "excerpt": "限价计算证据",
                    }
                ],
            },
        )
        item_source = client.calls[-1][3][0]["payload"]["source"]
        assert item_source["origin"] == "mcp"
        assert item_source["agent_key_id"] == "k-1"
        assert item_source["code_ref"]["file_path"] == "billing/limit.py"
        assert item_source["doc_refs"][0]["content_hash"] == "hash-1"
        assert item_source["evidence"][0]["evidence_id"] == "ev-1"
        assert result["submission_id"] == "sub-1"
        assert result["batch_id"] == "b-1"
        assert result["source_summaries"][0]["code_refs"] == 1
        assert result["source_summaries"][0]["doc_refs"] == 1
        assert result["source_summaries"][0]["evidence"] == 1
        assert result["evidence_refs"]

        multi = await tools["propose_knowledge"](
            operation_id="op-source-2",
            items=[
                {
                    "entity_type": "Glossary",
                    "title": "限价",
                    "content": "价格上限",
                    "properties": {"term": "限价", "definition": "价格上限"},
                    "source": {"evidence": [{"evidence_id": "ev-2", "kind": "note"}]},
                },
                {
                    "entity_type": "Glossary",
                    "title": "医保",
                    "content": "医保",
                    "properties": {"term": "医保", "definition": "医保"},
                },
            ],
            source={"doc_ref": {"raw_context_id": "ctx-shared"}},
        )
        items = client.calls[-1][3]
        assert items[0]["payload"]["source"]["doc_ref"]["raw_context_id"] == "ctx-shared"
        assert items[0]["payload"]["source"]["evidence"][0]["evidence_id"] == "ev-2"
        assert items[1]["payload"]["source"]["doc_ref"]["raw_context_id"] == "ctx-shared"
        assert multi["submission_id"] == "sub-1"

        updated = await tools["update_knowledge"](
            node_id="n-1",
            operation_id="op-update-source",
            expected_version=2,
            properties_patch={"definition": "新定义"},
            source={"evidence": [{"evidence_id": "ev-3", "kind": "review"}]},
        )
        update_payload = client.calls[-1][3][0]["payload"]
        assert update_payload["source"]["evidence"][0]["evidence_id"] == "ev-3"
        assert updated["submission_id"] == "sub-1"
        assert updated["source_summary"]["evidence"] == 1
    finally:
        reset_mcp_context(tokens)


@pytest.mark.asyncio
async def test_get_knowledge_batch_full_includes_payload_diff_and_created():
    class BatchClient(FakeServiceClient):
        async def get_knowledge_batch(self, principal, batch_id):
            self.calls.append(("batch", batch_id, principal))
            return {
                "batch_id": batch_id,
                "project_id": PROJECT_A,
                "submission_id": "sub-1",
                "operation_id": "op-1",
                "batch_type": "submit_dev_artifacts",
                "status": "approved",
                "summary": "1 item",
                "created": [{"node_id": "n-new", "node_type": "CodeSnippet", "title": "限价计算"}],
                "edges_created": 0,
                "targets": {
                    "n-target": {
                        "node_id": "n-target",
                        "type": "Requirement",
                        "title": "限价助手",
                        "status": "approved",
                        "version": 2,
                        "freshness": "active",
                    }
                },
                "items": [
                    {
                        "id": "i-1",
                        "seq": 1,
                        "item_type": "node",
                        "action": "update",
                        "entity_type": "Requirement",
                        "target_id": "n-target",
                        "payload": {
                            "node_id": "n-target",
                            "title": "限价助手（更新）",
                            "content": "更新后的正文",
                            "source": {
                                "origin": "mcp",
                                "code_refs": [{"file_path": "billing/limit.py"}],
                                "evidence": [{"evidence_id": "ev-1", "kind": "test"}],
                            },
                        },
                        "diff": {
                            "kind": "update",
                            "target_version": 2,
                            "changes": [{"field": "title", "before": "a", "after": "b"}],
                        },
                    }
                ],
            }

    tools, _, _ = _register(BatchClient())
    tokens = _context()
    try:
        full = await tools["get_knowledge_batch"](batch_id="b-1", detail_level="full")
        standard = await tools["get_knowledge_batch"](batch_id="b-1", detail_level="standard")
    finally:
        reset_mcp_context(tokens)
    item = full["items"][0]
    assert full["created"][0]["node_id"] == "n-new"
    assert full["created_count"] == 1
    assert item["payload"]["content"] == "更新后的正文"
    assert item["payload"]["source"]["code_refs"][0]["file_path"] == "billing/limit.py"
    assert item["diff"]["changes"][0]["field"] == "title"
    assert item["source_summary"]["code_refs"] == 1
    assert item["source_summary"]["evidence"] == 1
    assert item["target"]["title"] == "限价助手"
    std_item = standard["items"][0]
    assert "payload" not in std_item
    assert std_item["diff_fields"] == ["title"]
    assert standard["created_count"] == 1


@pytest.mark.asyncio
async def test_get_submission_multi_locator_and_not_found_errors():
    client = FakeServiceClient()
    tools, _, _ = _register(client)
    tokens = _context()
    try:
        by_submission = await tools["get_submission"](submission_id="sub-1")
        by_batch = await tools["get_submission"](batch_id="b-1")
        by_operation = await tools["get_submission"](operation_id="op-1")
        missing_operation = await tools["get_submission"](operation_id="missing-op")
        no_locator = await tools["get_submission"]()
    finally:
        reset_mcp_context(tokens)
    assert by_submission["resolved_by"] == "submission_id"
    assert by_submission["total"] == 1
    assert by_batch["resolved_by"] == "batch_id"
    assert by_batch["batch_id"] == "b-1"
    assert by_batch["batches"][0]["submission_id"] == "sub-1"
    assert by_operation["resolved_by"] == "operation_id"
    assert by_operation["batch_id"] == "b-op"
    assert by_operation["submission_id"] == "sub-op"
    assert missing_operation["error"]["code"] == "SUBMISSION_NOT_FOUND"
    assert no_locator["error"]["code"] == "INVALID_ARGUMENTS"

    class EmptySubmissionClient(FakeServiceClient):
        async def list_submission_batches(self, principal, submission_id):
            return {"submission_id": submission_id, "batches": []}

    class InvalidLocatorClient(FakeServiceClient):
        async def get_knowledge_batch(self, principal, batch_id):
            raise ServiceClientError("VALIDATION_ERROR", "batch_id invalid", status_code=422)

    tools2, _, _ = _register(EmptySubmissionClient())
    tokens2 = _context()
    try:
        missing = await tools2["get_submission"](submission_id="other-project-sub")
        trimmed = await tools2["get_submission"](batch_id="  b-1  ")
    finally:
        reset_mcp_context(tokens2)
    assert missing["error"]["code"] == "SUBMISSION_NOT_FOUND"
    assert missing["error"]["hint"]
    assert trimmed["resolved_by"] == "batch_id"
    assert trimmed["batch_id"] == "b-1"

    tools3, _, _ = _register(InvalidLocatorClient())
    tokens3 = _context()
    try:
        invalid = await tools3["get_submission"](batch_id="not-a-uuid")
    finally:
        reset_mcp_context(tokens3)
    assert invalid["error"]["code"] == "INVALID_ARGUMENTS"


@pytest.mark.asyncio
async def test_get_knowledge_context_empty_and_invalid_seed_metadata():
    class EmptySearchClient(FakeServiceClient):
        async def query_knowledge(self, project_id, query, **kwargs):
            return {"fused": []}

    tools, _, _ = _register(EmptySearchClient())
    tokens = _context()
    try:
        invalid = await tools["get_knowledge_context"](
            query="无匹配", seed_policy="bad-policy"
        )
        empty = await tools["get_knowledge_context"](query="无匹配")
    finally:
        reset_mcp_context(tokens)
    assert invalid["error"]["code"] == "INVALID_ARGUMENTS"
    assert empty["needs_disambiguation"] is False
    assert empty["source_revisions"] == {}
    assert empty["evidence_refs"] == []
    assert empty["budget_used"]["chars"] == __import__(
        "services.integration.mcp_format", fromlist=["json_size"]
    ).json_size(empty)
    assert empty["retrieval_timing_ms"]["total_before_budget"] >= 0


@pytest.mark.asyncio
async def test_session_not_found_semantics_in_client_and_tools():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={"detail": {"error": {"code": "SESSION_NOT_FOUND", "message": "missing"}}},
        )

    client = ServiceClient()
    client._cognitive_rt_url = "http://cognitive.test"
    client._output_url = "http://output.test"
    client._client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        headers={"X-Internal-API-Key": client._internal_key},
    )
    try:
        with pytest.raises(ServiceClientError) as detail_err:
            await client.get_session_detail("missing")
        assert detail_err.value.code == "SESSION_NOT_FOUND"
        assert detail_err.value.status_code == 404
        with pytest.raises(ServiceClientError) as evidence_err:
            await client.get_evidence("missing")
        assert evidence_err.value.code == "SESSION_NOT_FOUND"
        with pytest.raises(ServiceClientError) as report_err:
            await client.get_latest_report("missing")
        assert report_err.value.code == "SESSION_NOT_FOUND"
    finally:
        await client.close()

    class MissingSessionClient(FakeServiceClient):
        async def get_session_detail(self, session_id):
            raise ServiceClientError("SESSION_NOT_FOUND", "missing", status_code=404)

    tools, _, _ = _register(MissingSessionClient())
    tokens = _context()
    try:
        detail = await tools["get_session_detail"](session_id="missing")
        evidence = await tools["get_evidence"](session_id="missing")
        report = await tools["read_report"](session_id="missing")
    finally:
        reset_mcp_context(tokens)
    for result in (detail, evidence, report):
        assert result["error"]["code"] == "SESSION_NOT_FOUND"
        assert "list_sessions" in result["error"]["hint"]
