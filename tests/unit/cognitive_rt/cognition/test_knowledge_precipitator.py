"""KnowledgePrecipitator 候选提取 + outbox 持久化/投递测试。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from reqradar.cognitive_rt.cognition.knowledge_precipitator import KnowledgePrecipitator
from reqradar.infrastructure.knowledge import KnowledgeServiceError
from reqradar.infrastructure.knowledge_outbox import process_outbox_batch
from reqradar.kernel.models import KnowledgeOutbox


class FakeClient:
    def __init__(self, *, fail: bool = False):
        self.fail = fail
        self.calls: list[dict] = []

    async def submit(
        self,
        principal,
        *,
        project_id,
        operation_id,
        items,
        batch_type="submit_knowledge",
        submission_id=None,
    ):
        self.calls.append(
            {
                "principal": principal,
                "project_id": project_id,
                "operation_id": operation_id,
                "items": items,
                "batch_type": batch_type,
            }
        )
        if self.fail:
            raise KnowledgeServiceError("down", status_code=503, code="KNOWLEDGE_UNAVAILABLE")
        return {"batch_id": f"b-{operation_id}", "status": "pending_review"}


def _agent_data():
    return {
        "evidence_list": [
            {
                "id": "ev-001",
                "type": "term",
                "source": "llm_extract:限流",
                "content": "限流: 限制单位时间内的请求数量",
                "confidence": "high",
                "dimensions": ["understanding"],
            },
            {
                "id": "ev-002",
                "type": "analysis",
                "source": "step:1",
                "content": "存在风险：令牌未吊销可能导致泄露风险",
                "confidence": "high",
                "dimensions": ["risk"],
            },
            {
                "id": "ev-003",
                "type": "history",
                "source": "incident",
                "content": "2026-12-01 登录服务故障导致宕机 10 分钟",
                "confidence": "medium",
                "dimensions": ["risk"],
            },
        ],
        "dimension_status": {"risk": {"status": "sufficient"}},
        "final_report_data": {
            "risks": [
                {
                    "description": "刷新令牌未绑定设备",
                    "severity": "high",
                    "mitigation": "增加设备指纹",
                },
            ],
            "structured_constraints": [
                {
                    "description": "所有接口必须走统一鉴权中间件",
                    "constraint_type": "architecture",
                    "scope": "global",
                    "severity": "high",
                }
            ],
            "constraints": ["密码必须使用 bcrypt 存储"],
            "impact_modules": [
                {
                    "path": "src/auth",
                    "module": "auth",
                    "relevance": "high",
                    "relevance_reason": "登录鉴权核心模块",
                },
                {"path": "docs", "relevance": "low", "relevance_reason": "文档"},
            ],
            "decision_summary": {
                "summary": "采用短期 access token + refresh token",
                "decisions": [
                    {
                        "decision": "采用短期 access token + refresh token",
                        "context": "降低泄露风险",
                    },
                    "登录接口统一限流",
                ],
            },
        },
    }


def test_extract_candidates_covers_new_types_and_provenance():
    p = KnowledgePrecipitator(client=FakeClient(), deliver_now=False)
    candidates = p.extract_candidates(_agent_data(), project_id="p1", session_id="s1", user_id="u1")
    by_type: dict[str, list[dict]] = {}
    for c in candidates:
        by_type.setdefault(c["entity_type"], []).append(c)
        assert c["source"]["origin"] == "analysis"
        assert c["source"]["project_id"] == "p1"
        assert c["source"]["session_id"] == "s1"
    for required in ("Glossary", "Risk", "Constraint", "ModuleProfile", "Decision", "Incident"):
        assert required in by_type, required
    glossary = by_type["Glossary"][0]
    assert glossary["properties"]["term"] == "限流"
    assert "definition" in glossary["properties"]
    assert glossary["source"]["evidence_id"] == "ev-001"
    ev = glossary["source"]["evidence"][0]
    assert ev["evidence_id"] == "ev-001"
    assert ev["source_uri"] == "llm_extract:限流"
    assert ev["excerpt"] == "限流: 限制单位时间内的请求数量"
    assert ev["observed_at"]
    assert ev["session_id"] == "s1"
    assert ev["kind"] == "session_evidence"
    assert ev["confidence"] == 0.9

    # 风险维度候选同样带长期证据摘要
    risk_dim = next(
        r
        for r in by_type["Risk"]
        if r["properties"].get("risk_type") == "dimension_risk"
    )
    assert risk_dim["source"]["evidence"][0]["evidence_id"] in {"ev-002", "ev-003"}
    assert risk_dim["source"]["evidence"][0]["session_id"] == "s1"
    # report 来源候选带 report 摘要证据
    constraint = by_type["Constraint"][0]
    report_ev = constraint["source"]["evidence"][0]
    assert report_ev["kind"] == "report"
    assert report_ev["source_uri"] == "report:s1"
    assert report_ev["excerpt"][:1] == "{"
    assert all(c["properties"].get("module_name") != "docs" for c in by_type["ModuleProfile"])
    assert len(by_type["Decision"]) == 2
    assert by_type["Decision"][0]["properties"]["stage"] == "analysis"
    assert by_type["Decision"][0]["properties"]["status"] == "proposed"
    assert all(
        c["properties"]["severity"] in {"low", "medium", "high", "critical"}
        for c in by_type["Risk"]
    )


def test_extract_candidates_uses_report_terms_and_modules_without_relevance():
    p = KnowledgePrecipitator(client=FakeClient(), deliver_now=False)
    data = {
        "evidence_list": [],
        "final_report_data": {
            "terms": [
                {
                    "term": "7天无理由退货",
                    "definition": "签收后 7 天内可申请无理由退货",
                    "domain": "售后服务",
                }
            ],
            "impact_modules": [
                {
                    "module": "客服FAQ知识源",
                    "path": "FAQ.md",
                    "reason": "当前唯一业务文档来源",
                },
                {
                    "module": "低相关文档",
                    "path": "docs",
                    "relevance": "low",
                    "reason": "仅参考资料",
                },
            ],
        },
    }
    candidates = p.extract_candidates(data, project_id="p1", session_id="s1")
    glossaries = [c for c in candidates if c["entity_type"] == "Glossary"]
    modules = [c for c in candidates if c["entity_type"] == "ModuleProfile"]
    assert len(glossaries) == 1
    assert glossaries[0]["properties"]["term"] == "7天无理由退货"
    assert glossaries[0]["properties"]["domain"] == "售后服务"
    assert len(modules) == 1
    assert modules[0]["properties"]["module_name"] == "客服FAQ知识源"
    assert modules[0]["properties"]["module_kind"] == "business"
    assert modules[0]["properties"]["paths"] == ["FAQ.md"]


def test_evidence_excerpt_truncated_to_500():
    from reqradar.cognitive_rt.cognition.knowledge_precipitator import _evidence_entry

    entry = _evidence_entry(
        {"id": "ev-long", "content": "y" * 800, "source_uri": "src/long.py"},
        "s-1",
        "2026-12-23T00:00:00+00:00",
    )
    assert len(entry["excerpt"]) == 500
    assert entry["evidence_id"] == "ev-long"
    assert entry["source_display_name"] == "long.py"


def test_evidence_entry_without_id_still_generated():
    from reqradar.cognitive_rt.cognition.knowledge_precipitator import _evidence_entry

    entry = _evidence_entry({"content": "hello", "source": "src/a.py"}, "s-1", "t")
    assert entry["evidence_id"] is None
    assert entry["source_uri"] == "src/a.py"
    assert entry["excerpt"] == "hello"


def test_document_evidence_generates_doc_refs_without_fabrication():
    p = KnowledgePrecipitator(client=FakeClient(), deliver_now=False)
    data = _agent_data()
    data["evidence_list"].append(
        {
            "id": "ev-doc-1",
            "type": "analysis",
            "source": "doc:rc-1#p2",
            "content": "存在风险：文档中的接口说明缺少限流约定",
            "confidence": "high",
            "raw_context_id": "rc-1",
            "source_id": "doc:p1:req.md",
            "content_hash": "sha256-abc",
            "section_path": "2.1 接口约定",
            "page_number": 2,
            "dimensions": ["risk"],
        }
    )
    candidates = p.extract_candidates(data, project_id="p1", session_id="s1")
    doc_risk = next(
        c for c in candidates if c["source"].get("evidence_id") == "ev-doc-1"
    )
    assert doc_risk["source"]["doc_refs"][0] == {
        "raw_context_id": "rc-1",
        "source_id": "doc:p1:req.md",
        "content_hash": "sha256-abc",
        "section_path": "2.1 接口约定",
        "page_number": 2,
    }
    # 缺少 raw_context_id/content_hash 时不编造 doc_refs
    plain = next(c for c in candidates if c["source"].get("evidence_id") == "ev-001")
    assert "doc_refs" not in plain["source"]


def test_code_evidence_generates_code_refs_only_with_indexed_revision():
    p = KnowledgePrecipitator(client=FakeClient(), deliver_now=False)
    data = _agent_data()
    data["project_indexed_revision"] = "rev-abc"
    data["evidence_list"] = [
        {
            "id": "ev-code-1",
            "type": "analysis",
            "source": "src/auth/login.py:12",
            "content": "存在风险：登录入口缺少限流",
            "confidence": "high",
            "dimensions": ["risk"],
        }
    ]
    candidates = p.extract_candidates(data, project_id="p1", session_id="s1")
    assert candidates
    assert candidates[0]["source"]["code_refs"][0] == {
        "source_id": "repo:p1",
        "repo_revision": "rev-abc",
        "file_path": "src/auth/login.py",
        "symbol_kind": "file",
    }
    # 无 indexed_revision 时跳过，不编造 code_refs
    data.pop("project_indexed_revision")
    candidates_without = p.extract_candidates(data, project_id="p1", session_id="s1")
    assert "code_refs" not in candidates_without[0]["source"]


@pytest.mark.asyncio
async def test_precipitate_persists_outbox_idempotently_and_delivers(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    client = FakeClient()
    p = KnowledgePrecipitator(client=client, session_factory=factory)
    ok = await p.precipitate(pid, "session-1", _agent_data(), user_id="user-1")
    assert ok is True
    # 一次分析聚合为一个审批批次/一条 outbox
    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["batch_type"] == "submit_knowledge"
    assert call["principal"].role == "service"
    node_items = [item for item in call["items"] if item["item_type"] == "node"]
    edge_items = [item for item in call["items"] if item["item_type"] == "edge"]
    assert len(node_items) >= 6
    assert len(edge_items) == len(node_items) - 1
    assert all(item["action"] == "create" for item in call["items"])
    assert all(item["entity_type"] == "relates_to" for item in edge_items)
    assert all(
        item["payload"]["source"]["origin"] == "analysis" for item in node_items
    )
    assert all(item["payload"]["source"]["evidence"] for item in node_items)

    async with factory() as session:
        rows = (await session.execute(select(KnowledgeOutbox))).scalars().all()
        assert len(rows) == 1
        assert len(rows[0].payload["items"]) == len(call["items"])
        assert all(r.status == "delivered" for r in rows)

    # 重复沉淀相同数据 -> operation_id 幂等，不新增 outbox、不重复投递
    calls_before = len(client.calls)
    ok2 = await p.precipitate(pid, "session-1", _agent_data(), user_id="user-1")
    assert ok2 is True
    assert len(client.calls) == calls_before
    async with factory() as session:
        assert len((await session.execute(select(KnowledgeOutbox))).scalars().all()) == 1


@pytest.mark.asyncio
async def test_precipitate_keeps_pending_when_service_unavailable_then_worker_delivers(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    failing = FakeClient(fail=True)
    p = KnowledgePrecipitator(client=failing, session_factory=factory)
    ok = await p.precipitate(pid, "session-down", _agent_data())
    assert ok is True  # 持久化成功即不丢候选
    async with factory() as session:
        rows = (await session.execute(select(KnowledgeOutbox))).scalars().all()
        assert len(rows) == len(failing.calls)
        assert all(r.status == "pending" and r.retry_count == 1 for r in rows)
        assert all("KNOWLEDGE_UNAVAILABLE" in (r.last_error or "") for r in rows)

    good = FakeClient()
    # 把 next_retry_at 提前以立即重试
    from datetime import UTC, datetime

    async with factory() as session:
        for r in (await session.execute(select(KnowledgeOutbox))).scalars().all():
            r.next_retry_at = datetime.now(UTC)
        await session.commit()
    result = await process_outbox_batch(factory, good, limit=50)
    assert result["counts"]["delivered"] == len(rows)
    async with factory() as session:
        rows2 = (await session.execute(select(KnowledgeOutbox))).scalars().all()
        assert all(r.status == "delivered" for r in rows2)


@pytest.mark.asyncio
async def test_build_candidate_outbox_entries_splits_over_batch_limit(monkeypatch):
    from reqradar.cognitive_rt.cognition.knowledge_precipitator import (
        build_candidate_outbox_entries,
    )
    from reqradar.knowledge_svc.config import get_settings

    monkeypatch.setattr(get_settings(), "MAX_ITEMS_PER_BATCH", 10)
    candidates = [
        {
            "entity_type": "Decision" if index == 0 else "Constraint",
            "title": f"候选 {index}",
            "content": f"内容 {index}",
            "properties": {},
            "tags": [],
            "source": {"origin": "analysis"},
        }
        for index in range(12)
    ]
    entries = build_candidate_outbox_entries(candidates, session_id="session-large")
    assert len(entries) == 3
    assert len({operation_id for operation_id, _ in entries}) == 3
    all_node_refs: list[str] = []
    for operation_id, payload in entries:
        items = payload["items"]
        assert len(items) <= 10
        refs = {
            item["payload"]["ref"]
            for item in items
            if item["item_type"] == "node"
        }
        all_node_refs.extend(sorted(refs))
        for edge in (item for item in items if item["item_type"] == "edge"):
            assert edge["payload"]["from_ref"] in refs
            assert edge["payload"]["to_ref"] in refs
        assert operation_id.startswith("analysis:session-large:")
    expected_refs = (
        [f"cand-{index}" for index in range(5)]
        + [f"cand-{index}" for index in range(5)]
        + [f"cand-{index}" for index in range(2)]
    )
    assert sorted(all_node_refs) == sorted(expected_refs)


@pytest.mark.asyncio
async def test_precipitate_empty_or_missing_session_factory():
    p = KnowledgePrecipitator(client=FakeClient(), deliver_now=False)
    assert await p.precipitate("p", "s", {"evidence_list": []}) is True
    assert await p.precipitate("p", "s", _agent_data()) is False


@pytest.mark.asyncio
async def test_runner_completes_when_knowledge_service_unavailable(
    runtime_pg, seed_project, tmp_path, scripted_llm_client
):
    """故障隔离：knowledge-service 不可用时分析仍完成报告，候选保留 outbox 待重试。"""
    from reqradar.cognitive_rt.cognition.runner import run_react_analysis
    from reqradar.cognitive_rt.runtime.checkpoint import CheckpointManager
    from reqradar.cognitive_rt.runtime.checkpoint_storage import CheckpointStorage
    from reqradar.cognitive_rt.runtime.runner_factory import create_runner_components
    from tests.mock_llm import (
        AUTH_FILE_SENTINEL,
        DEFAULT_REQUIREMENT_TEXT,
        EXPECTED_REPORT_DATA,
    )

    (tmp_path / "auth.py").write_text(
        f'def login():\n    return "{AUTH_FILE_SENTINEL}"\n', encoding="utf-8"
    )
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)

    class DownKnowledgeClient:
        async def search(self, *args, **kwargs):
            raise KnowledgeServiceError("down", status_code=503, code="KNOWLEDGE_UNAVAILABLE")

        async def submit(self, *args, **kwargs):
            raise KnowledgeServiceError("down", status_code=503, code="KNOWLEDGE_UNAVAILABLE")

        async def close(self):
            return None

    agent, llm, registry = create_runner_components(
        session_id="runner-kb-down",
        requirement_text=DEFAULT_REQUIREMENT_TEXT,
        project_id=project_id,
        user_id="user-1",
        config={"depth": "quick"},
        repo_path=str(tmp_path),
        llm_client=scripted_llm_client,
    )
    report = await run_react_analysis(
        agent=agent,
        llm_client=llm,
        tool_registry=registry,
        config={"depth": "quick"},
        requirement_text=DEFAULT_REQUIREMENT_TEXT,
        session_id="runner-kb-down",
        checkpoint_mgr=CheckpointManager(storage=CheckpointStorage()),
        db_session_factory=factory,
        knowledge_client=DownKnowledgeClient(),
    )
    assert report == EXPECTED_REPORT_DATA

    async with factory() as session:
        rows = (await session.execute(select(KnowledgeOutbox))).scalars().all()
        assert rows
        assert all(r.status == "pending" and r.retry_count == 1 for r in rows)
        assert all("KNOWLEDGE_UNAVAILABLE" in (r.last_error or "") for r in rows)
