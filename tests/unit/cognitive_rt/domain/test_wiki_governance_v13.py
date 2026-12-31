"""P5 Session/Project Wiki、RunInputSnapshot、Nomination 与审批后认知版本闭环测试。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from reqradar.cognitive_rt.domain import run as run_service
from reqradar.cognitive_rt.domain import session as session_service
from reqradar.cognitive_rt.domain.models import AnalysisAuditLog, RunInputSnapshot
from reqradar.cognitive_rt.finalization.candidates import (
    detect_candidates_from_session,
    finalization_candidate_detector,
)
from reqradar.cognitive_rt.harness.input_snapshot import build_run_input_snapshot
from reqradar.cognitive_rt.runtime.wiki import RuntimeWikiService
from reqradar.cognitive_rt.cognition.tools.runtime_wiki import ReadRuntimeWikiTool, WriteRuntimeWikiTool
from reqradar.cognitive_rt.cognition.tools.project_wiki import SearchProjectWikiTool
from reqradar.ingestion.cognition_version import (
    consume_approval_event,
    create_cognition_reconcile_task,
    execute_reconcile_task,
    get_project_cognition_version,
)
from reqradar.kernel.models import CognitionBuildTask, ProjectCognitionVersion, RuntimeWiki
from reqradar.knowledge_svc.wiki import service as project_wiki_service
from reqradar.knowledge_svc.wiki.models import KnowledgeNomination
from reqradar.knowledge_svc.db.base import Base as KnowledgeBase
import reqradar.knowledge_svc.wiki.models  # noqa: F401
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


async def _make_session(runtime_pg, seed_project):
    project_id = await seed_project(runtime_pg["async_factory"])
    async with runtime_pg["async_factory"]() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-1")
        await db.commit()
    return project_id, s


async def test_session_wiki_fields_search_policy_and_projection(runtime_pg, seed_project):
    project_id, s = await _make_session(runtime_pg, seed_project)
    service = RuntimeWikiService(runtime_pg["async_factory"])
    await service.ensure_wiki(s["session_id"], project_id)
    await service.upsert_entry(
        s["session_id"], project_id, section="findings", key="k1", content="登录需要限流",
        memory_type="ASSUMPTION", confidence=0.4, source_refs=[{"evidence_id": "ev-1"}],
        expires_at=datetime.now(UTC) + timedelta(days=7), created_by="agent-1",
    )
    await service.upsert_entry(
        s["session_id"], project_id, section="findings", key="k2", content="旧决策", memory_type="DECISION",
    )
    await service.upsert_entry(
        s["session_id"], project_id, section="findings", key="k3", content="已替代结论", memory_type="FINDING",
        status="SUPERSEDED",
    )
    wiki = await service.get_wiki(s["session_id"], project_id=project_id)
    e1 = [e for e in wiki["entries"] if e["key"] == "k1"][0]
    assert e1["memory_type"] == "ASSUMPTION" and e1["unverified"] is True
    assert e1["expires_at"] and e1["source_refs"] == [{"evidence_id": "ev-1"}] and e1["schema_version"] == "v1"
    # 默认不返回 SUPERSEDED；历史查询可返回
    default_hits = await service.search_entries(s["session_id"], project_id=project_id, memory_type="FINDING")
    assert default_hits == []
    history_hits = await service.search_entries(
        s["session_id"], project_id=project_id, memory_type="FINDING", include_history=True
    )
    assert [h["key"] for h in history_hits] == ["k3"]
    kw_hits = await service.search_entries(s["session_id"], project_id=project_id, keyword="限流")
    assert [h["key"] for h in kw_hits] == ["k1"]
    # content 是投影：破坏后可从条目重建
    async with runtime_pg["async_factory"]() as db:
        row = (await db.execute(select(RuntimeWiki))).scalars().first()
        row.content = {"broken": True}
        await db.commit()
    rebuilt = await service.rebuild_projection(s["session_id"], project_id=project_id)
    assert "broken" not in rebuilt["content"] and rebuilt["content"]["sections"]["findings"]["k1"]["memory_type"] == "ASSUMPTION"

    # 工具过滤检索
    read_tool = ReadRuntimeWikiTool(session_id=s["session_id"], project_id=project_id, wiki_service=service)
    res = await read_tool.execute(keyword="限流", memory_type="ASSUMPTION")
    assert res.success and res.structured_data["total"] == 1
    assert res.structured_data["entries"][0]["unverified"] is True

    # 冻结与 30 天清理（保留审计/引用元数据，不影响 Project Wiki）
    await service.freeze_wiki(s["session_id"])
    async with runtime_pg["async_factory"]() as db:
        row = (await db.execute(select(RuntimeWiki))).scalars().first()
        row.frozen_at = datetime.now(UTC) - timedelta(days=45)
        await db.commit()
    cleaned = await service.cleanup_expired(retention_days=30, reference_checker=lambda *a: False)
    assert cleaned == {"checked": 1, "deleted": 1, "protected": 0}
    async with runtime_pg["async_factory"]() as db:
        audits = (await db.execute(select(AnalysisAuditLog).where(AnalysisAuditLog.action == "session_wiki.cleanup"))).scalars().all()
        assert len(audits) == 1
        meta = audits[0].context
        assert meta["session_id"] == s["session_id"] and meta["entry_refs"]
    again = await service.cleanup_expired(retention_days=30, reference_checker=lambda *a: False)
    assert again == {"checked": 0, "deleted": 0, "protected": 0}


async def test_run_input_snapshot_immutable_against_wiki_changes(runtime_pg, seed_project):
    project_id, s = await _make_session(runtime_pg, seed_project)
    service = RuntimeWikiService(runtime_pg["async_factory"])
    await service.upsert_entry(s["session_id"], project_id, section="s", key="k", content="v1", memory_type="FACT")
    factory = runtime_pg["async_factory"]
    async with factory() as db:
        run1 = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS")
        await db.commit()
    async with factory() as db:
        sess = await session_service.get_session_row(db, s["session_id"])
        snap1 = await build_run_input_snapshot(
            db, run_id=run1["id"], session_row=sess, cognition_version=3,
            project_wiki_search=lambda project_id: {"items": [{"id": "pw1", "content": "project-v3"}]},
        )
        await db.commit()
    assert snap1["cognition_version"] == 3
    assert snap1["session_wiki_snapshot"]["entries"][0]["content"] == "v1"
    assert snap1["project_wiki_snapshot"]["entries"][0]["content"] == "project-v3"
    # 运行期修改 Wiki 不影响当前快照
    await service.upsert_entry(s["session_id"], project_id, section="s", key="k", content="v2", memory_type="FACT")
    async with factory() as db:
        sess = await session_service.get_session_row(db, s["session_id"])
        snap_again = await build_run_input_snapshot(
            db, run_id=run1["id"], session_row=sess, cognition_version=4,
            project_wiki_search=lambda project_id: {"items": [{"id": "pw1", "content": "project-v4"}]},
        )
        assert snap_again["id"] == snap1["id"]
        assert snap_again["session_wiki_snapshot"]["entries"][0]["content"] == "v1"
        assert snap_again["cognition_version"] == 3
        rows = (await db.execute(select(RunInputSnapshot))).scalars().all()
        assert len(rows) == 1


async def test_candidate_detector_only_generates_candidates(runtime_pg, seed_project):
    project_id, s = await _make_session(runtime_pg, seed_project)
    factory = runtime_pg["async_factory"]
    async with factory() as db:
        run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS")
        await run_service.save_run_result(
            db, run["id"],
            {"conclusions": [{"statement": "统一鉴权中间件必须校验令牌"}, {"statement": "短"}]},
        )
        await db.commit()
    async with factory() as db:
        sess = await session_service.get_session_row(db, s["session_id"])
        candidates = await detect_candidates_from_session(db, sess)
        assert len(candidates) == 1
        assert candidates[0]["source_type"] == "FINALIZATION"
        result = await finalization_candidate_detector(db=db, session_row=sess)
        assert result["candidates"] == 1 and result["formal_knowledge_written"] is False


async def test_project_wiki_tool_and_consumption_no_vector(wiki_db=None):
    from reqradar.cognitive_rt.cognition.tools.knowledge_lookup import record_consumption_for_nodes

    class FakeKnowledgeClient:
        service_id = "cognitive-rt"

        def __init__(self):
            self.consumptions = []

        async def project_wiki_search(self, principal, **payload):
            return {"items": [
                {"id": "1", "status": "CONFLICTED", "memory_type": "FACT", "content": "冲突项"},
                {"id": "2", "status": "ACTIVE", "memory_type": "ASSUMPTION", "content": "假设项", "unverified": True},
            ]}

        async def record_consumption(self, principal, **payload):
            self.consumptions.append(payload)
            return {"reference_count": 1}

    client = FakeKnowledgeClient()
    pid = str(uuid4())
    tool = SearchProjectWikiTool(session_id="s1", project_id=pid, knowledge_client=client)
    res = await tool.execute(keyword="冲突")
    assert res.success and res.structured_data["total"] == 2
    assert res.structured_data["items"][0]["note"]
    assert res.structured_data["items"][1]["unverified"] is True
    await record_consumption_for_nodes(client, project_id=pid, node_ids=["k1", "k2"], session_id="s1", run_id="r1")
    assert len(client.consumptions) == 2
    assert client.consumptions[0]["knowledge_id"] == "k1"


async def test_nomination_submit_closed_and_approval_cognition_version_chain(runtime_pg, seed_project):
    project_id = await seed_project(runtime_pg["async_factory"])
    factory = runtime_pg["async_factory"]
    # Knowledge nomination: completed/approved 后禁止补充
    kdb_path = None
    # approval chain on main DB (project_cognition_version owned by ingestion)
    calls = {"reconcile": 0}

    def reconcile(project_id: str):
        calls["reconcile"] += 1
        if calls["reconcile"] == 1:
            raise RuntimeError("knowledge index not ready")
        return {"reconciled": True}

    first = await consume_approval_event(
        factory, project_id=project_id, nomination_id="n-1", approval_batch_id="b-1",
        idempotency_key="approval:1", reconcile_fn=reconcile,
    )
    assert first["status"] == "failed"
    async with factory() as db:
        task = (await db.execute(select(CognitionBuildTask))).scalars().first()
        assert task.status == "failed" and "not ready" in (task.error or "")
        assert (await db.execute(select(ProjectCognitionVersion))).scalars().all() == []
        version_before = await get_project_cognition_version(db, project_id)
        assert version_before["version_no"] == 0

    # 重试同一审批事件成功并递增版本
    second = await consume_approval_event(
        factory, project_id=project_id, nomination_id="n-1", approval_batch_id="b-1",
        idempotency_key="approval:1", reconcile_fn=reconcile,
    )
    assert second["status"] == "succeeded"
    async with factory() as db:
        v = await get_project_cognition_version(db, project_id)
        assert v["version_no"] == 1 and v["source_nomination_id"] == "n-1"
    # 重复事件幂等不重复递增
    third = await consume_approval_event(
        factory, project_id=project_id, nomination_id="n-1", approval_batch_id="b-1",
        idempotency_key="approval:1", reconcile_fn=reconcile,
    )
    assert third.get("idempotent") is True
    async with factory() as db:
        versions = (await db.execute(select(ProjectCognitionVersion))).scalars().all()
        assert len(versions) == 1 and versions[0].version_no == 1
    # 第二次审批事件递增到 2
    fourth = await consume_approval_event(
        factory, project_id=project_id, nomination_id="n-2", approval_batch_id="b-2",
        idempotency_key="approval:2", reconcile_fn=reconcile,
    )
    assert fourth["status"] == "succeeded" and fourth["version"]["version_no"] == 2


async def test_knowledge_nomination_completion_blocks_supplement():
    db_path = None
    import tempfile
    from pathlib import Path

    tmp = Path(tempfile.mkdtemp())
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp / 'k.db'}",
        execution_options={"schema_translate_map": {"knowledge": None}},
    )
    async with engine.begin() as conn:
        await conn.run_sync(KnowledgeBase.metadata.create_all)
    kfactory = async_sessionmaker(engine, expire_on_commit=False)
    project = str(uuid4())
    async with kfactory() as db:
        n = await project_wiki_service.create_nomination(
            db, project_id=project, title="规则", content="规则 A", source_type="USER", actor="u1"
        )
        await project_wiki_service.submit_nomination(db, n["id"], approval_batch_id="batch-1", actor="u1")
        await db.commit()
        await project_wiki_service.update_nomination_processing(db, n["id"], stage="approval", status="succeeded")
        await project_wiki_service.update_nomination_processing(db, n["id"], stage="written", status="succeeded")
        await project_wiki_service.update_nomination_processing(db, n["id"], stage="indexed", status="succeeded")
        await project_wiki_service.update_nomination_processing(db, n["id"], stage="cognition_build", status="succeeded")
        await project_wiki_service.update_nomination_processing(db, n["id"], stage="reconcile", status="succeeded")
        await db.commit()
        row = await db.get(KnowledgeNomination, project_wiki_service._uuid(n["id"]))
        assert row.status == "completed"
        with pytest.raises(project_wiki_service.WikiDomainError) as exc:
            await project_wiki_service.submit_nomination(db, n["id"], actor="u1")
        assert exc.value.code == "NOMINATION_CLOSED"
    await engine.dispose()
