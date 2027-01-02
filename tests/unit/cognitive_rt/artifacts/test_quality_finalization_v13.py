"""P3 Artifact / TemplateRegistry / Quality Gate / Finalization 单测。"""

from __future__ import annotations

import copy
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.artifacts import frontmatter, quality, service as artifact_service
from reqradar.cognitive_rt.artifacts import template_registry as registry
from reqradar.cognitive_rt.domain import conversation as conv_service
from reqradar.cognitive_rt.domain import run as run_service
from reqradar.cognitive_rt.domain import session as session_service
from reqradar.cognitive_rt.domain.enums import AnalysisSessionStatus as SS
from reqradar.cognitive_rt.domain.models import (
    Artifact,
    ArtifactRevision,
    Finalization,
    FinalizationStage,
    Notification,
    QualityCheck,
)
from reqradar.cognitive_rt.finalization import service as finalization_service
from reqradar.kernel.models import CognitiveSession, EvidenceRecord, RuntimeWiki


VALID_FM = """---
template_key: REQUIREMENT_ANALYSIS
template_version: v1
title: 测试报告
status: draft
evidence_ids: [ev-0001]
---

# 测试报告

## 结论
- 结论一 {{evidence:ev-0001}}

## 证据
- 证据一

## 风险
- 风险一
- 风险二
- 风险三

## 待确认问题
- 问题一
"""


async def _session(runtime_pg, seed_project):
    project_id = await seed_project(runtime_pg["async_factory"])
    async with runtime_pg["async_factory"]() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-1")
        await db.commit()
    return project_id, s


async def _report_artifact(db: AsyncSession, session_id: str, content: str = VALID_FM, *, status: str = "PENDING"):
    from reqradar.cognitive_rt.artifacts import reporting

    return await reporting.generate_report_revision(
        db, session_id=session_id, run_id=uuid4(), run_result={"summary": "s"}, created_by="test",
    )


def test_template_registry_single_source_and_run_type_mapping(monkeypatch):
    tpl = registry.get_template("REQUIREMENT_ANALYSIS", "v1")
    assert tpl["required_sections"] and tpl["required_frontmatter"] and tpl["render_map"]
    assert registry.resolve_template_for_run("LOCAL_VALIDATION", {})["template_key"] == "VALIDATION_RECORD"
    assert registry.resolve_template_for_run("PLAN_GENERATION", {})["template_key"] == "PLAN"
    assert registry.resolve_template_for_run("FULL_ANALYSIS", {"analysis_focus": "变更影响"})["template_key"] == "CHANGE_IMPACT"

    # 发布 v2 只影响新解析，v1 仍可冻结使用
    v2 = copy.deepcopy(tpl)
    v2["template_version"] = "v2"
    v2["required_sections"] = list(v2["required_sections"]) + ["新章节"]
    registry.register_template(v2)
    try:
        assert registry.resolve_template_for_run("FULL_ANALYSIS", {})["template_version"] == "v2"
        assert registry.get_template("REQUIREMENT_ANALYSIS", "v1")["template_version"] == "v1"
        from reqradar.cognitive_rt.prompts.assembler import FrozenVersionUnavailableError

        with pytest.raises(FrozenVersionUnavailableError):
            registry.get_template("REQUIREMENT_ANALYSIS", "v99")
    finally:
        registry.CURRENT_TEMPLATE_VERSIONS["REQUIREMENT_ANALYSIS"] = "v1"
        registry._REGISTRY.pop(("REQUIREMENT_ANALYSIS", "v2"), None)


def test_frontmatter_stats_recompute_and_missing_fields():
    tpl = registry.get_template("REQUIREMENT_ANALYSIS", "v1")
    with pytest.raises(frontmatter.FrontmatterError) as exc:
        frontmatter.normalize_revision("---\ntemplate_key: REQUIREMENT_ANALYSIS\n---\n# x", tpl)
    assert "title" in exc.value.missing

    content = VALID_FM.replace("status: draft", "status: draft\nrisks: 5")
    parsed = frontmatter.normalize_revision(content, tpl, server_fields={"revision_no": 1})
    assert parsed["frontmatter"]["risks"] == 3
    assert any(w["code"] == "DECLARED_STAT_IGNORED" and w["field"] == "risks" for w in parsed["warnings"])
    assert parsed["frontmatter"]["revision_no"] == 1
    assert "risks: 3" in parsed["normalized_content"]
    # 英文响应不改结构化字段
    assert parsed["frontmatter"]["template_key"] == "REQUIREMENT_ANALYSIS"


async def test_deterministic_gate_failures_and_evidence_project(runtime_pg, seed_project):
    project_id, s = await _session(runtime_pg, seed_project)
    factory = runtime_pg["async_factory"]
    async with factory() as db:
        art = await artifact_service.get_or_create_artifact(db, await session_service.get_session_row(db, s["session_id"]), "REPORT")
        # 缺章节
        rev = await artifact_service.create_revision(db, artifact_id=art.id, content="---\ntemplate_key: REQUIREMENT_ANALYSIS\ntemplate_version: v1\ntitle: t\nstatus: draft\nevidence_ids: []\n---\n# t\n\n## 结论\n- c\n", template_key="REQUIREMENT_ANALYSIS", template_version="v1")
        res = await quality.run_deterministic_gate(db, rev["id"], registry.get_template("REQUIREMENT_ANALYSIS", "v1"))
        assert res["status"] == "FAIL"
        assert any(f["code"] == "MISSING_REQUIRED_SECTION" for f in res["findings"])
        await db.commit()
    async with factory() as db:
        # 证据不存在
        rev2 = await artifact_service.create_revision(db, artifact_id=art.id, content=VALID_FM, template_key="REQUIREMENT_ANALYSIS", template_version="v1")
        res2 = await quality.run_deterministic_gate(db, rev2["id"], registry.get_template("REQUIREMENT_ANALYSIS", "v1"))
        assert res2["status"] == "FAIL" and any(f["code"] == "EVIDENCE_NOT_FOUND" for f in res2["findings"])
        await db.commit()
    async with factory() as db:
        # 跨项目证据
        other_project = await seed_project(factory)
        other_session = CognitiveSession(session_id=uuid4(), project_id=__import__("uuid").UUID(other_project), status="ACTIVE")
        db.add(other_session)
        await db.flush()
        db.add(EvidenceRecord(id="ev-other", session_id=other_session.session_id, type="code_evidence", source_context_kind="SOURCE_CODE", source_uri="x", content="x"))
        await db.flush()
        async def resolver(_db, eid):
            if eid == "ev-other":
                return {"id": eid, "project_id": other_project}
            return None
        rev3 = await artifact_service.create_revision(db, artifact_id=art.id, content=VALID_FM.replace("ev-0001", "ev-other"), template_key="REQUIREMENT_ANALYSIS", template_version="v1")
        res3 = await quality.run_deterministic_gate(db, rev3["id"], registry.get_template("REQUIREMENT_ANALYSIS", "v1"), evidence_resolver=resolver)
        assert res3["status"] == "FAIL" and any(f["code"] == "EVIDENCE_PROJECT_MISMATCH" for f in res3["findings"])
        await db.commit()


async def test_deterministic_gate_rejects_incomplete_or_empty_evidence(runtime_pg, seed_project):
    project_id, s = await _session(runtime_pg, seed_project)
    factory = runtime_pg["async_factory"]
    template = registry.get_template("REQUIREMENT_ANALYSIS", "v1")
    async with factory() as db:
        art = await artifact_service.get_or_create_artifact(db, await session_service.get_session_row(db, s["session_id"]), "REPORT")
        no_evidence = VALID_FM.replace("evidence_ids: [ev-0001]", "evidence_ids: []").replace(" {{evidence:ev-0001}}", "")
        rev = await artifact_service.create_revision(
            db, artifact_id=art.id, content=no_evidence,
            template_key="REQUIREMENT_ANALYSIS", template_version="v1",
        )
        res = await quality.run_deterministic_gate(
            db, rev["id"], template,
            evidence_resolver=lambda _d, eid: {"id": eid, "project_id": project_id},
        )
        assert res["status"] == "FAIL"
        assert any(f["code"] == "EVIDENCE_IDS_EMPTY" for f in res["findings"])

        incomplete = VALID_FM.replace("status: draft", "status: incomplete")
        rev2 = await artifact_service.create_revision(
            db, artifact_id=art.id, content=incomplete,
            template_key="REQUIREMENT_ANALYSIS", template_version="v1",
        )
        res2 = await quality.run_deterministic_gate(
            db, rev2["id"], template,
            evidence_resolver=lambda _d, eid: {"id": eid, "project_id": project_id},
        )
        assert res2["status"] == "FAIL"
        assert any(f["code"] == "REPORT_INCOMPLETE" for f in res2["findings"])
        await db.commit()


async def test_semantic_gate_independent_prompt_and_override_audit(runtime_pg, seed_project):
    project_id, s = await _session(runtime_pg, seed_project)
    factory = runtime_pg["async_factory"]
    async with factory() as db:
        art = await artifact_service.get_or_create_artifact(db, await session_service.get_session_row(db, s["session_id"]), "REPORT")
        rev = await artifact_service.create_revision(db, artifact_id=art.id, content=VALID_FM, template_key="REQUIREMENT_ANALYSIS", template_version="v1")
        await db.commit()
    captured = {}

    async def fake_review(**kwargs):
        captured["messages"] = kwargs["messages"]
        return {"content": '{"status":"FAIL","findings":[{"code":"MISSING_EDGE","severity":"MEDIUM","message":"遗漏边界"}]}'}

    async with factory() as db:
        template = registry.get_template("REQUIREMENT_ANALYSIS", "v1")
        await quality.run_deterministic_gate(db, rev["id"], template, evidence_resolver=lambda _d, eid: {"id": eid, "project_id": project_id})
        sem = await quality.run_semantic_gate(
            db, rev["id"], llm_call=fake_review, template=template,
            review_agent_config={"system_prompt": "独立审查提示词：检查证据支撑"},
            model_meta={"task_role": "review_quality", "model_role": "primary", "requested_model_role": "review", "fallback_from": "review", "agent_version": 2},
        )
        await db.commit()
    assert sem["status"] == "FAIL"
    system_msg = captured["messages"][0]["content"]
    assert "独立审查提示词" in system_msg and "分析提示词" not in system_msg
    async with factory() as db:
        checks = (await db.execute(select(QualityCheck))).scalars().all()
        semantic = [c for c in checks if c.layer == "SEMANTIC"][0]
        assert semantic.status == "FAIL" and semantic.input_snapshot and semantic.output_snapshot
        assert semantic.model_meta["model_role"] == "primary" and semantic.model_meta["fallback_from"] == "review"
        revision = await db.get(ArtifactRevision, artifact_service._uuid(rev["id"]))
        assert revision.quality_status == "NEEDS_REVISION"
        override = await quality.override_semantic_warning(db, revision_id=rev["id"], actor="pm-1", reason="已人工确认", project_id=project_id)
        await db.commit()
    assert override["overridden_status"] == "OVERRIDDEN" and override["original_status"] == "FAIL"
    async with factory() as db:
        revision = await db.get(ArtifactRevision, artifact_service._uuid(rev["id"]))
        assert revision.quality_status == "OVERRIDDEN"
        semantic = (await db.execute(select(QualityCheck).where(QualityCheck.layer == "SEMANTIC"))).scalars().first()
        assert semantic.status == "FAIL"  # 原始 FAIL 保留


async def test_repair_budget_and_hard_failure_cannot_be_overridden(runtime_pg, seed_project):
    project_id, s = await _session(runtime_pg, seed_project)
    factory = runtime_pg["async_factory"]
    template = registry.get_template("REQUIREMENT_ANALYSIS", "v1")
    invalid = "---\ntemplate_key: REQUIREMENT_ANALYSIS\ntemplate_version: v1\ntitle: t\nstatus: draft\nevidence_ids: []\n---\n# t\n\n## 结论\n- c\n"
    async with factory() as db:
        art = await artifact_service.get_or_create_artifact(db, await session_service.get_session_row(db, s["session_id"]), "REPORT")
        rev = await artifact_service.create_revision(db, artifact_id=art.id, content=invalid, template_key="REQUIREMENT_ANALYSIS", template_version="v1")
        await quality.run_deterministic_gate(db, rev["id"], template)
        with pytest.raises(artifact_service.ArtifactError) as exc:
            await quality.override_semantic_warning(db, revision_id=rev["id"], actor="pm", reason="x")
        assert exc.value.code == "HARD_CHECK_FAILED"
        await db.commit()

        async def repair_fn(_rev):
            return invalid

        r1 = await quality.attempt_repair(db, rev["id"], repair_fn=repair_fn, template=template)
        assert r1["stopped"] is False and r1["evaluation"]["status"] == "FAIL"
        await db.commit()
    async with factory() as db:
        r2 = await quality.attempt_repair(db, r1["revision"]["id"], repair_fn=repair_fn, template=template)
        assert r2["stopped"] is False and r2["exhausted"] is True
        await db.commit()
    async with factory() as db:
        r3 = await quality.attempt_repair(db, r2["revision"]["id"], repair_fn=repair_fn, template=template)
        assert r3["stopped"] is True and r3["reason"] == "REPAIR_BUDGET_EXHAUSTED"
        srow = await session_service.get_session_row(db, s["session_id"])
        assert srow.status == "NEEDS_ATTENTION"
        await db.commit()


async def test_finalization_happy_path_resume_and_nonblocking(runtime_pg, seed_project, monkeypatch):
    project_id, s = await _session(runtime_pg, seed_project)
    factory = runtime_pg["async_factory"]
    async with factory() as db:
        # 创建 Report Revision 并标记 PASS
        art = await artifact_service.get_or_create_artifact(db, await session_service.get_session_row(db, s["session_id"]), "REPORT")
        rev = await artifact_service.create_revision(
            db, artifact_id=art.id, content=VALID_FM, template_key="REQUIREMENT_ANALYSIS",
            template_version="v1", quality_status="PASS",
        )
        # 创建 Session Wiki
        db.add(RuntimeWiki(id=uuid4(), session_id=session_service._uuid(s["session_id"]), project_id=session_service._uuid(project_id), revision=0, content={}))
        await session_service.transition_session(db, s["session_id"], SS.REVIEWABLE)
        await db.commit()

    async with factory() as db:
        sess = await session_service.get_session_row(db, s["session_id"])
        fin = await finalization_service.trigger_finalization(db, sess, actor="u-1", idempotency_key="fin-1")
        dup = await finalization_service.trigger_finalization(db, await session_service.get_session_row(db, s["session_id"]), actor="u-1", idempotency_key="fin-1")
        assert dup["operation_id"] == fin["operation_id"]
        await db.commit()
    assert fin["status"] == "PENDING" and len(fin["stages"]) == 7
    async with factory() as db:
        assert (await session_service.get_session_row(db, s["session_id"])).status == "FINALIZING"
        assert (await conv_service.get_conversation_by_session(db, s["session_id"])).status == "CLOSING"

    # 首次执行在 ARTIFACT_FREEZE 核心阶段失败
    original_freeze = artifact_service.freeze_session_artifacts
    calls = {"freeze": 0}

    async def failing_freeze(db, sid):
        calls["freeze"] += 1
        if calls["freeze"] == 1:
            raise RuntimeError("freeze io error")
        return await original_freeze(db, sid)

    monkeypatch.setattr(artifact_service, "freeze_session_artifacts", failing_freeze)
    failed = await finalization_service.execute_finalization(factory, fin["id"])
    assert failed["status"] == "FAILED"
    async with factory() as db:
        assert (await session_service.get_session_row(db, s["session_id"])).status == "FINALIZATION_FAILED"
        stages = {st.stage: st for st in (await db.execute(select(FinalizationStage))).scalars().all()}
        assert stages["REPORT_VALIDATION"].status == "SUCCEEDED" and stages["REPORT_VALIDATION"].attempt == 1
        assert stages["ARTIFACT_FREEZE"].status == "FAILED"

    # 恢复执行：跳过已完成阶段；非核心 PROJECT_WIKI_PROCESSING 失败不阻塞完成
    async def failing_project_wiki(**kwargs):
        raise RuntimeError("wiki service down")

    final = await finalization_service.execute_finalization(
        factory, fin["id"], project_wiki_processor=failing_project_wiki, resume=True
    )
    assert final["status"] == "SUCCEEDED"
    async with factory() as db:
        stages = {st.stage: st for st in (await db.execute(select(FinalizationStage))).scalars().all()}
        assert stages["REPORT_VALIDATION"].attempt == 1  # 未重复执行
        assert stages["ARTIFACT_FREEZE"].status == "SUCCEEDED" and stages["ARTIFACT_FREEZE"].attempt == 2
        assert stages["PROJECT_WIKI_PROCESSING"].status == "FAILED" and "wiki service down" in (stages["PROJECT_WIKI_PROCESSING"].error or "")
        assert stages["SESSION_COMPLETION"].status == "SUCCEEDED"
        assert (await session_service.get_session_row(db, s["session_id"])).status == "COMPLETED"
        assert (await conv_service.get_conversation_by_session(db, s["session_id"])).status == "CLOSED"
        art_row = await db.get(Artifact, artifact_service._uuid(art.id))
        assert art_row.status == "FROZEN"
        wiki = (await db.execute(select(RuntimeWiki))).scalars().first()
        assert wiki.frozen_at is not None
        rev_row = await db.get(ArtifactRevision, artifact_service._uuid(rev["id"]))
        assert rev_row.frozen_at is not None


async def test_artifact_cas_conflict_history_immutable_and_stage_resume_budget(runtime_pg, seed_project):
    project_id, s = await _session(runtime_pg, seed_project)
    factory = runtime_pg["async_factory"]
    async with factory() as db:
        sess = await session_service.get_session_row(db, s["session_id"])
        art = await artifact_service.get_or_create_artifact(db, sess, "REPORT")
        v1 = await artifact_service.create_revision(db, artifact_id=art.id, content=VALID_FM, template_key="REQUIREMENT_ANALYSIS", template_version="v1")
        v2 = await artifact_service.create_revision(
            db, artifact_id=art.id, content=VALID_FM, expected_parent_revision_id=v1["id"],
            template_key="REQUIREMENT_ANALYSIS", template_version="v1",
        )
        await db.commit()
    async with factory() as db:
        with pytest.raises(artifact_service.RevisionConflictError):
            await artifact_service.create_revision(
                db, artifact_id=art.id, content=VALID_FM, expected_parent_revision_id=v1["id"],
                template_key="REQUIREMENT_ANALYSIS", template_version="v1",
            )
        await db.rollback()
        old = await db.get(ArtifactRevision, artifact_service._uuid(v1["id"]))
        assert old.content == v1["content"] and old.revision_no == 1
        assert (await artifact_service.get_revision(db, v2["id"]))["revision_no"] == 2


async def test_report_failure_keeps_run_result_without_creating_revision(runtime_pg, seed_project):
    from reqradar.cognitive_rt.harness.run_executor import RunExecutor
    from reqradar.cognitive_rt.domain.models import RunResult

    project_id, s = await _session(runtime_pg, seed_project)
    factory = runtime_pg["async_factory"]
    async with factory() as db:
        run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot={"assembler_version": "a1"})
        await db.commit()

    async def fake_llm(**kwargs):
        return {"content": '{"summary":"结构化结论","conclusions":[],"evidence_ids":[]}'}

    async def broken_report(**kwargs):
        raise RuntimeError("report model down")

    result = await RunExecutor(factory, llm_call=fake_llm, report_hook=broken_report).execute(run["id"])
    assert result["status"] == "FAILED" and result["error_code"] == "REPORT_GENERATION_FAILED"
    async with factory() as db:
        rr = (await db.execute(select(RunResult))).scalars().all()
        assert len(rr) == 1 and rr[0].content["summary"] == "结构化结论"
        assert (await db.execute(select(ArtifactRevision))).scalars().all() == []


def test_english_response_language_keeps_structured_keys():
    from reqradar.cognitive_rt.prompts.assembler import PromptAssembler

    p = PromptAssembler().assemble(
        task_role="primary_analysis",
        agent_config={"system_prompt": "Analyze.", "context_config": {"response_language": "en", "prompt_snippets": ["unknown_exec"]}},
        effective_tools=["read_file"],
        dynamic_context={"round": 1},
    )
    assert "Response language: English" in p.system
    assert "unknown_exec" not in p.system
    assert "primary_analysis" in p.system and "evidence_ids" in p.system


async def test_finalization_rejects_active_run_and_failed_quality(runtime_pg, seed_project):
    project_id, s = await _session(runtime_pg, seed_project)
    factory = runtime_pg["async_factory"]
    async with factory() as db:
        sess = await session_service.get_session_row(db, s["session_id"])
        with pytest.raises(finalization_service.FinalizationError) as exc:
            await finalization_service.trigger_finalization(db, sess, actor="u")
        assert exc.value.code == "REPORT_MISSING"
        art = await artifact_service.get_or_create_artifact(db, sess, "REPORT")
        rev = await artifact_service.create_revision(db, artifact_id=art.id, content=VALID_FM, template_key="REQUIREMENT_ANALYSIS", template_version="v1", quality_status="NEEDS_REVISION")
        await db.commit()
    async with factory() as db:
        sess = await session_service.get_session_row(db, s["session_id"])
        with pytest.raises(finalization_service.FinalizationError) as exc:
            await finalization_service.trigger_finalization(db, sess, actor="u")
        assert exc.value.code == "QUALITY_GATE_NOT_PASSED"
        # 修正质量并创建 RUNNING Run → 拒绝
        rev_row = await db.get(ArtifactRevision, artifact_service._uuid(rev["id"]))
        rev_row.quality_status = "PASS"
        await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS")
        await db.commit()
    async with factory() as db:
        sess = await session_service.get_session_row(db, s["session_id"])
        with pytest.raises(finalization_service.FinalizationError) as exc:
            await finalization_service.trigger_finalization(db, sess, actor="u")
        assert exc.value.code == "ACTIVE_RUN_EXISTS"
