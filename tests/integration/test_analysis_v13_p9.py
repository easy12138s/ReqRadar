"""P9 复核缺口回归：生产装配/触发、工具回灌证据、质量门禁、安全边界。"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from reqradar.cognitive_rt.artifacts import reporting
from reqradar.cognitive_rt.domain import session as session_service
from reqradar.cognitive_rt.domain.models import (
    Artifact,
    ArtifactRevision,
    QualityCheck,
    Run,
    ToolExecution,
)
from reqradar.cognitive_rt.domain.principal import PrincipalError, sign_principal
from reqradar.cognitive_rt.harness.run_executor import RunExecutor
from reqradar.kernel.models import EvidenceRecord


def _report_markdown(template_key: str = "REQUIREMENT_ANALYSIS", template_version: str = "v1", evidence_ids: list[str] | None = None) -> str:
    sections = {
        "REQUIREMENT_ANALYSIS": ["结论", "证据", "风险", "待确认问题"],
        "PLAN": ["目标", "步骤", "风险", "验收"],
    }.get(template_key, ["结论", "证据", "风险", "待确认问题"])
    eids = json.dumps(evidence_ids or [], ensure_ascii=False)
    body = "\n\n".join(f"## {name}\n- 内容" for name in sections)
    return (
        "---\n"
        f"template_key: {template_key}\n"
        f"template_version: {template_version}\n"
        "title: P9 测试报告\n"
        "status: draft\n"
        f"evidence_ids: {eids}\n"
        "---\n\n"
        f"# P9 测试报告\n\n{body}\n"
    )


def _template_pair(messages: list[dict]) -> tuple[str, str]:
    text = json.dumps(messages, ensure_ascii=False)
    key = re.search(r'"template_key"\s*:\s*"([A-Z_]+)"', text)
    version = re.search(r'"template_version"\s*:\s*"([^"]+)"', text)
    return (key.group(1) if key else "REQUIREMENT_ANALYSIS", version.group(1) if version else "v1")


@asynccontextmanager
async def _production_app(runtime_pg, monkeypatch):
    """使用生产 server.app 的真实 lifespan；只用 monkeypatch 替换统一 LLM 平台调用边界。"""
    from reqradar.cognitive_rt.runtime import llm_callbacks, server as rt_server

    monkeypatch.setenv("INTERNAL_API_KEY", "dev-internal-key")
    monkeypatch.setenv("PRINCIPAL_SIGNING_KEY", "dev-internal-key")
    monkeypatch.setenv("JWT_SECRET", "p9-test-jwt-secret-at-least-32-bytes")
    monkeypatch.setenv("LLM_API_KEY", "sk-p9-test-key")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("LLM_CREDENTIAL_MASTER_KEY", base64.b64encode(b"p9-master-key-32-bytes-padding!!").decode())
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("KNOWLEDGE_SERVICE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("INGESTION_SERVICE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ANALYSIS_RUN_WORKER_ENABLED", "1")
    monkeypatch.setenv("ANALYSIS_WORKER_POLL_INTERVAL", "0.05")
    monkeypatch.setattr(rt_server, "DATABASE_URL", str(runtime_pg["engine"].url))
    monkeypatch.setattr(rt_server, "INTERNAL_API_KEY", "dev-internal-key")
    fake_state = {"calls": []}

    async def fake_invoke(session_factory, *, task_role, messages, tools=None, agent=None, run=None, **kwargs):
        fake_state["calls"].append({"task_role": task_role, "messages": messages, "tools": tools or []})
        if task_role == "primary_analysis":
            payload = {
                "schema_version": "v1",
                "summary": "P9 结论",
                "conclusions": [{"statement": "登录需要失败次数限制", "evidence_ids": []}],
                "evidence_ids": [],
                "impact_scope": {"modules": ["auth"]},
                "risks": [{"description": "暴力破解"}],
                "assumptions": [],
                "open_questions": [],
                "verification_points": [],
            }
            return {"content": json.dumps(payload, ensure_ascii=False)}
        if task_role == "report_generation":
            key, version = _template_pair(messages)
            return {"content": _report_markdown(key, version)}
        if task_role == "review_quality":
            return {"content": json.dumps({"status": "PASS", "findings": []})}
        if task_role == "conversation_intent":
            return {"content": json.dumps({"intent": "READ_ONLY_QUERY", "params": {}, "confidence": 0.9})}
        if task_role == "conversation_reply":
            return {"content": "好的。"}
        return {"content": "{}"}

    monkeypatch.setattr(llm_callbacks, "invoke_task_llm", fake_invoke)

    async with rt_server.lifespan(rt_server.app):
        yield rt_server.app, fake_state


async def _wait_run_terminal(factory, run_id: str, timeout: float = 8.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        async with factory() as db:
            row = await db.get(Run, UUID(run_id))
            if row is not None and row.status in ("SUCCESS", "PARTIAL", "FAILED", "CANCELLED"):
                return row
        await asyncio.sleep(0.1)
    raise AssertionError("Run 未在超时内到达终态")


async def test_production_lifespan_wires_hooks_and_bff_run_executes_automatically(runtime_pg, seed_project, monkeypatch):
    project_id = await seed_project(runtime_pg["async_factory"])
    async with _production_app(runtime_pg, monkeypatch) as (app, fake_state):
        # 10.1 生产 lifespan 必须装配全部 v1.3 hooks，且 readiness 通过
        for name in (
            "run_llm_call", "tool_executor", "report_llm_call", "conversation_llm_call",
            "semantic_review_llm_call", "conversation_dispatcher", "conversation_intent_agent",
            "conversation_reply_agent", "project_wiki_search", "project_wiki_processor",
            "candidate_detector", "usage_aggregator", "run_worker",
        ):
            assert getattr(app.state, name, None) is not None, f"missing hook {name}"
        server_client = AsyncClient(transport=ASGITransport(app=app), base_url="http://internal")
        ready = await server_client.get("/ready")
        assert ready.status_code == 200, ready.text

        # 10.2 通过 BFF 薄代理创建 Session/Run，由生产 worker 自动消费，不手工注入 app.state 或调用内部 execute
        from services.api import analysis_proxy

        admin = {"user_id": str(uuid4()), "username": "admin", "is_superuser": True, "role": "admin"}
        from fastapi import FastAPI

        bff = FastAPI()
        bff.include_router(
            analysis_proxy.build_analysis_router(
                current_user_dep=lambda: admin, db_session_dep=lambda: None
            )
        )
        real_async_client = httpx.AsyncClient

        def _bff_http_client(**kwargs):
            kwargs.pop("transport", None)
            return real_async_client(transport=ASGITransport(app=app), **kwargs)

        monkeypatch.setattr(analysis_proxy.httpx, "AsyncClient", _bff_http_client)
        async with real_async_client(transport=ASGITransport(app=bff), base_url="http://bff") as bff_client:
            created = await bff_client.post(
                "/api/v2/analysis/sessions",
                json={"project_id": project_id, "title": "P9-生产链路", "input_snapshot": {"requirement_text": "登录改造"}},
            )
            assert created.status_code == 201, created.text
            session_id = created.json()["session_id"]
            run_resp = await bff_client.post(
                f"/api/v2/analysis/sessions/{session_id}/runs",
                json={"run_type": "FULL_ANALYSIS"},
            )
            assert run_resp.status_code == 201, run_resp.text
            run_id = run_resp.json()["id"]
            row = await _wait_run_terminal(runtime_pg["async_factory"], run_id)
            assert row.status == "SUCCESS"
            detail = await bff_client.get(f"/api/v2/analysis/sessions/{session_id}")
            assert detail.status_code == 200, detail.text
            assert detail.json()["status"] == "REVIEWABLE"
            assert detail.json()["artifacts"][0]["artifact_type"] == "REPORT"

        # 10.3/10.5 主流程自动执行 report_generation + 确定性/语义质量门禁并落检查记录
        async with runtime_pg["async_factory"]() as db:
            revs = (await db.execute(select(ArtifactRevision))).scalars().all()
            assert len(revs) == 1
            assert revs[0].quality_status == "PASS"
            checks = (await db.execute(select(QualityCheck))).scalars().all()
            assert {c.layer for c in checks} == {"DETERMINISTIC", "SEMANTIC"}
        roles = [c["task_role"] for c in fake_state["calls"]]
        assert "primary_analysis" in roles and "report_generation" in roles and "review_quality" in roles
        await server_client.aclose()


async def test_tool_feedback_evidence_and_quality_repair(runtime_pg, seed_project):
    project_id = await seed_project(runtime_pg["async_factory"])
    factory = runtime_pg["async_factory"]
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        await db.commit()
    snapshot = {
        "assembler_version": "a1",
        "agents": {
            "primary_analysis": {"system_prompt": "分析提示词", "tools": ["read_file", "search_code"]},
            "report_generation": {"system_prompt": "报告提示词", "model_role": "report"},
        },
        "effective_tools": ["read_file", "search_code"],
        "template": {
            "template_key": "REQUIREMENT_ANALYSIS", "template_version": "v1", "title": "需求分析报告",
            "required_sections": ["结论", "证据", "风险", "待确认问题"],
            "optional_sections": ["影响范围", "假设", "验证要点", "建议"],
            "required_frontmatter": ["template_key", "template_version", "title", "status", "evidence_ids"],
            "stat_fields": ["risks", "modules", "open_questions", "evidence_ids", "revision_no", "source_run_id", "validation_status"],
            "render_map": {},
        },
    }
    async with factory() as db:
        from reqradar.cognitive_rt.domain import run as run_service

        run = await run_service.create_run(
            db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=snapshot
        )
        await db.commit()
    state = {"primary_round": 0, "report_calls": 0, "second_prompt": "", "tool_evidence_id": ""}

    async def fake_llm(**kwargs):
        role = kwargs.get("task_role")
        if role == "primary_analysis":
            state["primary_round"] += 1
            if state["primary_round"] == 1:
                return {"content": "需要工具", "tool_calls": [{"name": "read_file", "arguments": {"path": "a.py"}}]}
            msgs = kwargs.get("messages") or []
            state["second_prompt"] = "\n".join(str(m.get("content") or "") for m in msgs if isinstance(m, dict))
            m = re.search(r'"evidence_id":\s*"([0-9a-f]{32})"', state["second_prompt"])
            eid = m.group(1) if m else ""
            state["tool_evidence_id"] = eid
            return {
                "content": json.dumps({
                    "summary": "ok",
                    "conclusions": [{"statement": "有证据", "evidence_ids": [eid] if eid else []}],
                    "evidence_ids": [eid] if eid else [],
                    "risks": [],
                    "open_questions": [],
                }, ensure_ascii=False)
            }
        if role == "report_generation":
            state["report_calls"] += 1
            key, version = _template_pair(kwargs.get("messages") or [])
            eid = state["tool_evidence_id"]
            if state["report_calls"] == 1:
                # 第一次故意缺失必需章节，触发确定性质量门禁 FAIL 与修复预算
                return {"content": _report_markdown(key, version, [eid] if eid else []).replace("## 风险", "## 其它")}
            return {"content": _report_markdown(key, version, [eid] if eid else [])}
        if role == "review_quality":
            return {"content": json.dumps({"status": "PASS", "findings": []})}
        return {"content": "{}"}

    async def fake_tool(name, args, effective_tools, **kwargs):
        assert name in effective_tools
        return "SECRET_TOOL_OUTPUT_123"

    result = await RunExecutor(factory, llm_call=fake_llm, tool_executor=fake_tool).execute(run["id"])
    assert result["status"] == "SUCCESS"
    # 10.4 工具结果回灌下一轮上下文（不是仅计数），并生成稳定证据
    assert "SECRET_TOOL_OUTPUT_123" in state["second_prompt"]
    assert state["tool_evidence_id"]
    async with factory() as db:
        evs = (await db.execute(select(EvidenceRecord))).scalars().all()
        assert len(evs) == 1 and evs[0].id == state["tool_evidence_id"]
        assert evs[0].content == json.dumps("SECRET_TOOL_OUTPUT_123")
        te = (await db.execute(select(ToolExecution))).scalars().first()
        assert te.output_ref.get("evidence_id") == state["tool_evidence_id"]
        revs = (
            await db.execute(select(ArtifactRevision).order_by(ArtifactRevision.revision_no.asc()))
        ).scalars().all()
        # 10.3 确定性失败后自动修复成功（v1 -> v2 auto_repair），最终质量 PASS
        assert len(revs) == 2
        assert revs[1].source_type == "auto_repair"
        assert revs[1].quality_status == "PASS"
        srow = await session_service.get_session_row(db, s["session_id"])
        assert srow.status == "REVIEWABLE"


def test_principal_admin_header_and_unsigned_fields_rejected(monkeypatch):
    monkeypatch.setenv("PRINCIPAL_SIGNING_KEY", "p9-signing-key")
    headers = sign_principal(
        user_id="u1", project_id="p1", roles=["viewer"], request_id="r1", method="POST", path="/x",
    )
    from reqradar.cognitive_rt.domain.principal import require_principal_from_headers

    tampered = {**headers, "X-Principal-Admin": "1"}
    with pytest.raises(PrincipalError) as exc:
        require_principal_from_headers(tampered, method="POST", path="/x", write=True)
    assert exc.value.code == "PRINCIPAL_INVALID"
    # 追加未签名 Idempotency-Key 同样破坏签名
    tampered2 = {**headers, "Idempotency-Key": "injected"}
    with pytest.raises(PrincipalError):
        require_principal_from_headers(tampered2, method="POST", path="/x", write=False)
    # BFF 通知代理对非管理员不得重签 owner（通过签名函数直接验证角色真实）
    assert "X-Principal-Admin" not in headers


def test_http_error_sanitizes_database_integrity_error():
    from sqlalchemy.exc import IntegrityError

    from reqradar.cognitive_rt.runtime.analysis_router import _http_error

    exc = IntegrityError(
        "INSERT INTO message ...", {"x": 1}, Exception("duplicate key value violates unique constraint uq_message")
    )
    resp = _http_error(exc)
    assert resp.status_code == 409
    detail_text = json.dumps(resp.detail, ensure_ascii=False)
    assert "UniqueViolation" not in detail_text and "INSERT" not in detail_text and "gkpj" not in detail_text
    assert resp.detail["error"]["code"] == "CONFLICT"


async def test_internal_create_run_rejects_client_override_fields(runtime_pg, seed_project, monkeypatch):
    project_id = await seed_project(runtime_pg["async_factory"])
    async with _production_app(runtime_pg, monkeypatch) as (app, _fake_state):
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://internal")
        user_id = str(uuid4())
        session_path = "/internal/v2/analysis/sessions"
        h = sign_principal(user_id=user_id, project_id=project_id, roles=["owner"], method="POST", path=session_path)
        h["X-Internal-API-Key"] = "dev-internal-key"
        created = await client.post(session_path, json={"project_id": project_id}, headers=h)
        assert created.status_code == 201, created.text
        sid = created.json()["session_id"]
        run_path = f"/internal/v2/analysis/sessions/{sid}/runs"
        h2 = sign_principal(user_id=user_id, project_id=project_id, roles=["owner"], method="POST", path=run_path)
        h2["X-Internal-API-Key"] = "dev-internal-key"
        r1 = await client.post(
            run_path, json={"run_type": "FULL_ANALYSIS", "profile_snapshot": {"effective_tools": ["shell_exec"]}}, headers=h2
        )
        assert r1.status_code == 400 and r1.json()["detail"]["error"]["code"] == "CLIENT_OVERRIDE_FORBIDDEN"
        r2 = await client.post(run_path, json={"run_type": "FULL_ANALYSIS", "budget_override": {"max_rounds": 999}}, headers=h2)
        assert r2.status_code == 400
        async with runtime_pg["async_factory"]() as db:
            runs = (await db.execute(select(Run).where(Run.session_id == UUID(sid)))).scalars().all()
            assert runs == []
        await client.aclose()


async def test_executor_denies_injected_tools_and_sanitizes_effective_tools(runtime_pg, seed_project):
    project_id = await seed_project(runtime_pg["async_factory"])
    factory = runtime_pg["async_factory"]
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        await db.commit()
    from reqradar.cognitive_rt.domain import run as run_service

    snapshot = {
        "assembler_version": "a1",
        "agents": {"primary_analysis": {"system_prompt": "p", "tools": ["read_file", "search_code"]}},
        "effective_tools": ["shell_exec"],
        "template": {
            "template_key": "REQUIREMENT_ANALYSIS", "template_version": "v1", "title": "t",
            "required_sections": ["结论", "证据", "风险", "待确认问题"],
            "optional_sections": [], "required_frontmatter": ["template_key", "template_version", "title", "status", "evidence_ids"],
            "stat_fields": [], "render_map": {},
        },
    }
    async with factory() as db:
        run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=snapshot)
        await db.commit()
    called = {"n": 0}

    async def fake_llm(**kwargs):
        if kwargs.get("task_role") == "primary_analysis":
            return {"content": "", "tool_calls": [{"name": "shell_exec", "arguments": {"cmd": "id"}}]}
        return {"content": "{}"}

    async def fake_tool(*args, **kwargs):
        called["n"] += 1
        return "should not execute"

    # 只跑一轮避免预算循环：把 max_rounds 限制在快照预算中由 run 行决定，这里直接取消后续循环
    from reqradar.cognitive_rt.harness.budgets import resolve_budget

    async with factory() as db:
        row = await run_service.get_run_row(db, run["id"])
        row.budget = {**resolve_budget("FULL_ANALYSIS"), "max_rounds": 1}
        await db.commit()
    result = await RunExecutor(factory, llm_call=fake_llm, tool_executor=fake_tool).execute(run["id"])
    assert called["n"] == 0
    async with factory() as db:
        te = (await db.execute(select(ToolExecution))).scalars().first()
        assert te is not None and te.status == "denied" and te.tool_name == "shell_exec"
        assert te.output_ref.get("evidence_id") is None
    assert result["status"] in ("PARTIAL", "FAILED")


async def test_legacy_startup_recovery_ignores_v13_active_sessions(runtime_pg, seed_project, monkeypatch, caplog):
    import logging

    project_id = await seed_project(runtime_pg["async_factory"])
    async with runtime_pg["async_factory"]() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        await db.commit()
    assert s["status"] == "ACTIVE"
    with caplog.at_level(logging.WARNING, logger="reqradar.cognitive_rt.runtime.session_api"):
        async with _production_app(runtime_pg, monkeypatch) as (_app, _fake_state):
            pass
    assert "Session 恢复失败" not in caplog.text
    assert "ACTIVE' is not a valid SessionStatus" not in caplog.text


async def test_notification_read_idor_rejected_and_bff_signs_real_role(runtime_pg, seed_project, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from reqradar.cognitive_rt.domain.models import Notification
    from services.api import analysis_notifications

    project_id = await seed_project(runtime_pg["async_factory"])
    async with _production_app(runtime_pg, monkeypatch) as (app, _fake_state):
        async with runtime_pg["async_factory"]() as db:
            n = Notification(recipient_user_id="victim-user", notification_type="P9_TEST", payload={})
            db.add(n)
            await db.commit()
            nid = str(n.notification_id)
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://internal")
        path = f"/internal/v2/analysis/notifications/{nid}/read"
        h = sign_principal(user_id="attacker-user", project_id=project_id, roles=["owner"], method="POST", path=path)
        h["X-Internal-API-Key"] = "dev-internal-key"
        r = await client.post(path, headers=h)
        assert r.status_code == 403
        async with runtime_pg["async_factory"]() as db:
            row = await db.get(Notification, UUID(nid))
            assert row.read_at is None
        await client.aclose()

    # BFF 通知代理对非管理员按真实项目角色签名，不得重签 owner
    captured: dict[str, str] = {}

    class _FakeResp:
        status_code = 200

        def json(self):
            return {"notifications": []}

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def request(self, method, url, params=None, json=None, headers=None):
            captured.update(headers or {})
            return _FakeResp()

    monkeypatch.setattr(analysis_notifications.httpx, "AsyncClient", lambda timeout=15.0: _FakeClient())
    user = {"user_id": "u-viewer", "is_superuser": False, "role": "user", "project_roles": {project_id: "viewer"}}
    bff = FastAPI()
    bff.include_router(analysis_notifications.build_notification_router(current_user_dep=lambda: user))
    with TestClient(bff) as tc:
        resp = tc.get("/api/v2/analysis/notifications")
        assert resp.status_code == 200
    assert captured.get("X-Principal-Roles") == "viewer"
    assert "X-Principal-Admin" not in captured


async def test_resume_restores_rounds_and_tool_counts_from_checkpoint(runtime_pg, seed_project):
    project_id = await seed_project(runtime_pg["async_factory"])
    factory = runtime_pg["async_factory"]
    from reqradar.cognitive_rt.domain import run as run_service

    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot={"assembler_version": "a1"})
        await run_service.save_checkpoint(
            db, run["id"], stage="after_tool",
            state={"rounds": 2, "tool_calls": 1, "last_summary": "x"},
        )
        await db.commit()
    seen_rounds = []

    async def fake_llm(**kwargs):
        role = kwargs.get("task_role")
        if role == "primary_analysis":
            seen_rounds.append(json.loads(kwargs["messages"][-1]["content"].split("\n", 1)[1].rsplit("\n", 1)[0]).get("round"))
            return {"content": json.dumps({"summary": "resumed", "conclusions": [], "evidence_ids": []})}
        if role == "report_generation":
            key, version = _template_pair(kwargs.get("messages") or [])
            return {"content": _report_markdown(key, version)}
        if role == "review_quality":
            return {"content": json.dumps({"status": "PASS", "findings": []})}
        return {"content": "{}"}

    result = await RunExecutor(factory, llm_call=fake_llm).execute(run["id"], resume=True)
    assert result["status"] == "SUCCESS"
    # checkpoint 中 rounds=2，恢复后第一轮应为 round=3
    assert seen_rounds and seen_rounds[0] == 3
    assert result["rounds_used"] == 3
    assert result["tool_calls_used"] == 1


async def test_llm_calls_run_outside_db_transaction_and_finalization_rejects_pending(runtime_pg, seed_project):
    from reqradar.cognitive_rt.artifacts import service as artifact_service
    from reqradar.cognitive_rt.artifacts import quality as quality_service
    from reqradar.cognitive_rt.artifacts import template_registry
    from reqradar.cognitive_rt.finalization import service as fin_service
    from reqradar.kernel.models import CognitiveSession

    project_id = await seed_project(runtime_pg["async_factory"])
    factory = runtime_pg["async_factory"]
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        await db.commit()
    template = template_registry.get_template("REQUIREMENT_ANALYSIS", "v1")

    async with factory() as db:
        sess = await session_service.get_session_row(db, s["session_id"])
        art = await artifact_service.get_or_create_artifact(db, sess, "REPORT")
        rev = await artifact_service.create_revision(
            db, artifact_id=art.id, content=_report_markdown(), session_row=sess,
            template_key="REQUIREMENT_ANALYSIS", template_version="v1",
        )
        await db.commit()
        # PENDING Revision 不能触发 Finalization（先于质量门禁检查）
        sess2 = await db.get(CognitiveSession, UUID(s["session_id"]))
        with pytest.raises(fin_service.FinalizationError) as exc:
            await fin_service.trigger_finalization(db, sess2, actor="u-p9", reason="test")
        assert exc.value.code == "QUALITY_GATE_NOT_PASSED"
        tx_flags = []

        async def fake_review(**kwargs):
            tx_flags.append(db.in_transaction())
            return {"content": json.dumps({"status": "PASS", "findings": []})}

        await quality_service.run_semantic_gate(db, rev["id"], llm_call=fake_review, template=template)
        await db.commit()
        assert tx_flags == [False]


# ── 独立 Review 二次修复回归（问题 1–14）─────────────────────────────────────


def _basic_snapshot(run_type: str = "FULL_ANALYSIS") -> dict:
    from reqradar.cognitive_rt.artifacts import template_registry

    tpl = template_registry.resolve_template_for_run(run_type, {})
    return {
        "schema_version": "v1",
        "run_type": run_type,
        "assembler_version": "a1",
        "template": tpl,
        "template_key": tpl["template_key"],
        "template_version": tpl["template_version"],
        "agents": {
            "primary_analysis": {"system_prompt": "分析", "tools": ["read_file", "search_code"]},
            "report_generation": {"system_prompt": "报告", "model_role": "report"},
            "review_quality": {"system_prompt": "审查", "model_role": "review"},
        },
        "effective_tools": [],
    }


def _fake_primary_and_report(calls: list | None = None):
    async def fake_llm(**kwargs):
        role = kwargs.get("task_role")
        if calls is not None:
            calls.append(kwargs)
        if role == "primary_analysis":
            return {"content": json.dumps({"summary": "ok", "conclusions": [{"statement": "结论成立"}], "evidence_ids": []}, ensure_ascii=False)}
        if role == "report_generation":
            key, version = _template_pair(kwargs.get("messages") or [])
            return {"content": _report_markdown(key, version)}
        if role == "review_quality":
            return {"content": json.dumps({"status": "PASS", "findings": []})}
        return {"content": "{}"}
    return fake_llm


async def test_dispatcher_plan_run_freezes_snapshot_and_passes_quality_gate(runtime_pg, seed_project, monkeypatch):
    from reqradar.cognitive_rt.domain import conversation as conv_service
    from reqradar.cognitive_rt.domain.principal import Principal
    from reqradar.cognitive_rt.conversation.dispatcher import ActionDispatcher
    from reqradar.cognitive_rt.harness import input_snapshot as input_snapshot_service
    from reqradar.cognitive_rt.domain.models import RunInputSnapshot

    async def fake_cog_version(pid):
        return 0

    monkeypatch.setattr(input_snapshot_service, "fetch_cognition_version", fake_cog_version)
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        await db.commit()
        srow = await session_service.get_session_row(db, s["session_id"])
        conv = await conv_service.get_conversation_by_session(db, srow.session_id)
        dispatcher = ActionDispatcher(project_wiki_search=lambda project_id: {"items": [{"id": "pw-1", "content": "wiki-fact"}]})
        disp = await dispatcher.dispatch(
            db, principal=Principal(user_id="u-p9", project_id=project_id, roles=["owner"]),
            session_row=srow, conversation_row=conv, intent="PLAN_GENERATION",
            params={"goal": "登录改造实施计划"}, confidence=0.95,
        )
        await db.commit()
        run_id = disp["run_id"]
        run_data = disp["data"]["run"]

    assert run_data["profile_snapshot"]["template"]["template_key"] == "PLAN"
    async with factory() as db:
        snaps = (await db.execute(select(RunInputSnapshot).where(RunInputSnapshot.run_id == UUID(run_id)))).scalars().all()
        assert len(snaps) == 1
        assert snaps[0].project_wiki_snapshot["entries"][0]["id"] == "pw-1"

    llm_calls: list = []

    async def plan_llm(**kw):
        role = kw.get("task_role")
        llm_calls.append(kw)
        if role == "primary_analysis":
            return {"content": json.dumps({"summary": "ok", "conclusions": [{"statement": "c"}], "evidence_ids": []}, ensure_ascii=False)}
        if role == "report_generation":
            return {"content": _report_markdown("PLAN", run_data["profile_snapshot"]["template"]["template_version"])}
        return {"content": json.dumps({"status": "PASS", "findings": []})}

    res = await RunExecutor(factory, llm_call=plan_llm).execute(run_id)
    assert res["status"] == "SUCCESS", res.get("error_message")
    # 报告与审查调用必须携带 session_id/project_id 上下文供执行记录/成本归因
    ctx_by_role = {c["task_role"]: c.get("context") for c in llm_calls if c["task_role"] in ("report_generation", "review_quality")}
    for role in ("report_generation", "review_quality"):
        ctx = ctx_by_role.get(role)
        assert ctx and ctx.get("session_id") == s["session_id"] and ctx.get("project_id") == project_id, (role, ctx)


async def test_waiting_user_supplement_requeues_and_worker_consumes(runtime_pg, seed_project):
    from reqradar.cognitive_rt.domain import run as run_service
    from reqradar.cognitive_rt.runtime.run_worker import RunWorker

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=_basic_snapshot())
        await run_service.claim_run(db, run["id"], owner="exec-1")
        await run_service.save_checkpoint(db, run["id"], stage="waiting_user", state={"rounds": 1, "tool_calls": 0}, frozen_versions=run["profile_snapshot"])
        await run_service.wait_for_user(db, run["id"], question="请补充业务规则")
        await db.commit()
        resumed = await run_service.resume_with_session_input(db, run["id"], content="规则A")
        await db.commit()

    assert resumed["status"] == "PENDING" and resumed["lease_owner"] is None
    w1 = RunWorker(factory, llm_call=_fake_primary_and_report(), process_finalizations=False)
    w2 = RunWorker(factory, llm_call=_fake_primary_and_report(), process_finalizations=False)
    assert w1._worker_id != w2._worker_id
    did_work = await w1._process_one_run()
    assert did_work is True
    async with factory() as db:
        row = await db.get(Run, UUID(run["id"]))
        assert row.status == "SUCCESS"


async def test_expired_running_run_recovered_by_worker_unblocks_new_run(runtime_pg, seed_project):
    from datetime import UTC, datetime, timedelta
    from reqradar.cognitive_rt.domain import run as run_service
    from reqradar.cognitive_rt.runtime.run_worker import RunWorker

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=_basic_snapshot())
        claimed = await run_service.claim_run(db, run["id"], owner="crashed-worker")
        row = await run_service.get_run_row(db, run["id"])
        row.lease_expires_at = datetime.now(UTC) - timedelta(seconds=30)
        await db.commit()

    w = RunWorker(factory, llm_call=_fake_primary_and_report(), process_finalizations=False)
    # 先把租约续期为未来，证明其它 owner 领取被拒；再改为过期证明可回收
    async with factory() as db:
        row = await run_service.get_run_row(db, run["id"])
        row.lease_expires_at = datetime.now(UTC) + timedelta(seconds=60)
        await db.commit()
        with pytest.raises(run_service.RunError):
            await run_service.claim_run(db, run["id"], owner="other-owner")
        row = await run_service.get_run_row(db, run["id"])
        row.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
        await db.commit()

    await w._process_one_run()
    async with factory() as db:
        row = await db.get(Run, UUID(run["id"]))
        assert row.status == "SUCCESS"
        # 恢复终态后 Session 可再次创建新 Run，不再被卡死锁死
        r_next = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=_basic_snapshot())
        assert r_next["status"] == "PENDING"
        await db.commit()


async def test_executor_renews_lease_and_restores_tool_results_on_resume(runtime_pg, seed_project):
    from datetime import UTC, datetime, timedelta
    from reqradar.cognitive_rt.domain import run as run_service

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=_basic_snapshot())
        await run_service.claim_run(db, run["id"], owner="exec-dead")
        row = await run_service.get_run_row(db, run["id"])
        row.lease_expires_at = datetime.now(UTC) - timedelta(seconds=10)
        await run_service.save_checkpoint(
            db, run["id"], stage="after_tool",
            state={
                "rounds": 1, "tool_calls": 1, "last_summary": "prev-tool",
                "tool_results": [{"tool_call_id": "c0", "name": "read_file", "status": "success", "output": "PREVIOUS_TOOL_OUTPUT_XYZ", "evidence_id": None}],
            },
            frozen_versions=run["profile_snapshot"],
        )
        await db.commit()

    seen_prompts = []
    lease_seen = []

    async def fake_llm(**kw):
        role = kw.get("task_role")
        if role == "primary_analysis":
            async with factory() as db:
                lease_seen.append((await run_service.get_run_row(db, run["id"])).lease_expires_at)
            text = "\n".join(str(m.get("content") or "") for m in kw.get("messages") or [])
            seen_prompts.append(text)
            return {"content": json.dumps({"summary": "ok", "conclusions": [{"statement": "c"}], "evidence_ids": []})}
        if role == "report_generation":
            key, version = _template_pair(kw.get("messages") or [])
            return {"content": _report_markdown(key, version)}
        return {"content": '{"status":"PASS","findings":[]}'}

    res = await RunExecutor(factory, llm_call=fake_llm).execute(run["id"], resume=True)
    assert res["status"] == "SUCCESS"
    assert seen_prompts and "PREVIOUS_TOOL_OUTPUT_XYZ" in seen_prompts[0]
    assert lease_seen and lease_seen[0] is not None
    exp = lease_seen[0].replace(tzinfo=UTC) if lease_seen[0].tzinfo is None else lease_seen[0]
    assert exp > datetime.now(UTC)


async def test_build_run_snapshot_rejects_missing_primary_tools(monkeypatch):
    from reqradar.llm import roles as llm_roles
    from reqradar.cognitive_rt.harness.tools import MissingRequiredToolsError

    async def fake_resolve(db, task_role, **kw):
        return {
            "agent": {"role": task_role, "model_role": "primary", "system_prompt": "p", "tools": [], "run_params": {}},
            "model_role": "primary", "agent_key": "a", "agent_version": 1, "profile_id": None, "profile_version": None,
        }

    monkeypatch.setattr(llm_roles, "resolve_role_config", fake_resolve)
    with pytest.raises(MissingRequiredToolsError):
        await llm_roles.build_run_snapshot(None, run_type="FULL_ANALYSIS")


async def test_invoke_task_llm_prefers_frozen_profile_snapshot(monkeypatch):
    from reqradar.cognitive_rt.runtime import llm_callbacks
    from reqradar.llm import roles as llm_roles

    frozen_pid = str(uuid4())
    fresh_pid = str(uuid4())
    captured: dict = {}

    async def fake_resolve(db, task_role, **kw):
        return {
            "agent": {"agent_id": str(uuid4()), "agent_key": "fresh", "agent_version": 99, "profile_id": fresh_pid},
            "profile_id": fresh_pid, "profile_version": 99, "model_role": "report",
        }

    class _FakeRT:
        def __init__(self, db): pass
        async def create_run(self, ctx):
            captured["ctx"] = ctx
            class _F: requested_model_id = "m"
            return _F()

    class _FakeClient:
        def __init__(self, rt, frozen, ctx): pass
        async def complete_with_tools(self, messages, tools):
            return {"content": "ok"}
        async def finish(self, status, error=None): pass

    monkeypatch.setattr(llm_roles, "resolve_role_config", fake_resolve)
    monkeypatch.setattr(llm_callbacks, "LLMRuntime", _FakeRT)
    monkeypatch.setattr(llm_callbacks, "RuntimeExecutionClient", _FakeClient)

    async def _dummy_session():
        yield None

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    fac = async_sessionmaker(engine)
    out = await llm_callbacks.invoke_task_llm(
        fac, task_role="report_generation", messages=[{"role": "user", "content": "x"}],
        agent={"profile_id": frozen_pid, "profile_version": 7, "agent_version": 3, "model_role": "report"},
        context={"session_id": str(uuid4()), "project_id": str(uuid4())},
    )
    assert out == {"content": "ok"}
    ctx = captured["ctx"]
    assert ctx.profile_id == frozen_pid and ctx.profile_version == 7 and ctx.agent_version == 3
    assert ctx.session_id and ctx.project_id
    await engine.dispose()


async def test_lifespan_candidate_and_wiki_processors_wire_nominations_and_release_tx(runtime_pg, seed_project, monkeypatch):
    from reqradar.infrastructure.knowledge import KnowledgeServiceClient
    from reqradar.cognitive_rt.domain import run as run_service
    from reqradar.kernel.models import RuntimeWiki, RuntimeWikiEntry

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    nom_calls = []
    tx_flags = []
    fail_wiki = {"on": True}

    async def fake_create_nomination(self, principal, **payload):
        nom_calls.append(payload)
        return {"nomination_id": str(uuid4()), "title": payload.get("title")}

    async def fake_wiki_upsert(self, principal, **payload):
        tx_flags.append(payload.get("key"))
        raise RuntimeError("knowledge-service down")

    monkeypatch.setattr(KnowledgeServiceClient, "create_nomination", fake_create_nomination)
    monkeypatch.setattr(KnowledgeServiceClient, "project_wiki_upsert", fake_wiki_upsert)

    async with _production_app(runtime_pg, monkeypatch) as (app, _):
        async with factory() as db:
            s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
            srow = await session_service.get_session_row(db, s["session_id"])
            run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=_basic_snapshot())
            await run_service.save_run_result(db, run["id"], {"conclusions": [{"statement": "数据库必须启用行级审计策略"}, {"statement": "接口超时不得超过三秒"}]})
            wiki = RuntimeWiki(session_id=srow.session_id, project_id=srow.project_id, revision=1)
            db.add(wiki)
            await db.flush()
            db.add(RuntimeWikiEntry(wiki_id=wiki.id, section="general", key="k1", content="业务规则内容", memory_type="FACT", status="ACTIVE", confidence=0.8))
            await db.commit()

            # Project Wiki 外呼失败不得静默假成功：应抛异常供阶段记 FAILED 并后台重试
            with pytest.raises(RuntimeError, match="Project Wiki 写入失败"):
                await app.state.project_wiki_processor(db=db, session_row=srow)
            await db.rollback()

            det = await app.state.candidate_detector(db=db, session_row=srow)
            await db.commit()

    assert det["candidates"] >= 2 and det["created_nominations"] == len(nom_calls) >= 2
    assert all(p["source_type"] == "FINALIZATION" for p in nom_calls)


async def test_finalization_noncore_failure_retries_without_duplicate_completion_and_concurrent_guard(runtime_pg, seed_project):
    from datetime import UTC, datetime, timedelta
    from reqradar.cognitive_rt.artifacts import service as artifact_service
    from reqradar.cognitive_rt.finalization import service as fin_service
    from reqradar.cognitive_rt.domain.models import Finalization, FinalizationStage, Notification

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        sess = await session_service.get_session_row(db, s["session_id"])
        art = await artifact_service.get_or_create_artifact(db, sess, "REPORT")
        await artifact_service.create_revision(
            db, artifact_id=art.id, content=_report_markdown(), session_row=sess,
            template_key="REQUIREMENT_ANALYSIS", template_version="v1", quality_status="PASS",
        )
        await db.commit()
        fin = await fin_service.trigger_finalization(db, sess, actor="u-p9", idempotency_key="fin-nc-1")
        await db.commit()
        fid = fin["id"]

    async def failing_wiki(**kw):
        raise RuntimeError("wiki service down")

    done1 = await fin_service.execute_finalization(factory, fid, project_wiki_processor=failing_wiki)
    assert done1["status"] == "SUCCEEDED"  # 非核心失败不阻塞 Session 完成
    async with factory() as db:
        srow = await session_service.get_session_row(db, s["session_id"])
        assert srow.status == "COMPLETED"
        fin_row = await db.get(Finalization, UUID(fid))
        assert fin_row.lease_expires_at is not None  # 已安排后台重试

    # 退避未到期：worker 不重复执行
    calls = {"n": 0}

    async def ok_wiki(**kw):
        calls["n"] += 1
        return {"processed": 0}

    early = await fin_service.execute_finalization(factory, fid, project_wiki_processor=ok_wiki)
    assert early["status"] == "SUCCEEDED" and calls["n"] == 0

    # 模拟退避到期重试：只重跑失败非核心阶段，不重跑已完成阶段、不重复发完成通知
    async with factory() as db:
        fin_row = await db.get(fin_service.Finalization, UUID(fid))
        fin_row.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()
    done2 = await fin_service.execute_finalization(factory, fid, project_wiki_processor=ok_wiki)
    assert done2["status"] == "SUCCEEDED" and calls["n"] == 1
    async with factory() as db:
        fin_row = await db.get(Finalization, UUID(fid))
        assert fin_row.lease_expires_at is None
        stage_rows = (await db.execute(select(FinalizationStage).where(FinalizationStage.finalization_id == UUID(fid)))).scalars().all()
        stages = {st.stage: st for st in stage_rows}
        assert stages["PROJECT_WIKI_PROCESSING"].status == "SUCCEEDED" and stages["PROJECT_WIKI_PROCESSING"].attempt == 2
        assert stages["REPORT_VALIDATION"].attempt == 1
        notifs = (await db.execute(select(Notification).where(Notification.session_id == UUID(s["session_id"])))).scalars().all()
        assert len([n for n in notifs if n.notification_type == "SESSION_COMPLETED"]) == 1


async def test_finalization_rejects_concurrent_executor_while_lease_held(runtime_pg, seed_project):
    from datetime import UTC, datetime, timedelta
    from reqradar.cognitive_rt.finalization import service as fin_service
    from reqradar.cognitive_rt.domain.models import Finalization

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        fin_row = Finalization(session_id=UUID(s["session_id"]), status="RUNNING", operation_id=f"op-{uuid4()}", lease_owner="w-1", lease_expires_at=datetime.now(UTC) + timedelta(seconds=60))
        db.add(fin_row)
        await db.commit()
        fid = str(fin_row.id)

    with pytest.raises(fin_service.FinalizationError) as exc:
        await fin_service.execute_finalization(factory, fid, lease_owner="w-2", resume=True)
    assert exc.value.code == "STATE_CONFLICT"


async def test_semantic_findings_passed_to_repair_and_repair_exception_uses_budget(runtime_pg, seed_project):
    from reqradar.cognitive_rt.domain import run as run_service

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=_basic_snapshot())
        await db.commit()

    state = {"review": 0, "repair": 0, "repair_prompts": []}

    async def fake_llm(**kw):
        role = kw.get("task_role")
        if role == "primary_analysis":
            return {"content": json.dumps({"summary": "ok", "conclusions": [{"statement": "c"}]})}
        if role == "review_quality":
            state["review"] += 1
            if state["review"] == 1:
                return {"content": json.dumps({"status": "FAIL", "findings": [{"code": "SEMANTIC_MISSING_DETAIL", "severity": "HIGH", "message": "缺少缓存失效策略说明"}]})}
            return {"content": json.dumps({"status": "PASS", "findings": []})}
        if role == "report_generation":
            is_repair = any("revision_content" in json.dumps(m, ensure_ascii=False) for m in (kw.get("messages") or []))
            if is_repair:
                state["repair"] += 1
                state["repair_prompts"].append(json.dumps(kw.get("messages") or [], ensure_ascii=False))
                if state["repair"] == 1:
                    raise RuntimeError("transient model timeout")
                key, version = _template_pair(kw.get("messages") or [])
                return {"content": _report_markdown(key, version)}
            key, version = _template_pair(kw.get("messages") or [])
            return {"content": _report_markdown(key, version)}
        return {"content": "{}"}

    # 初始 revision 用有效模板但语义 FAIL → 触发语义修复；第一次修复模型超时异常应消耗一次预算并继续第二次
    res = await RunExecutor(factory, llm_call=fake_llm).execute(run["id"])
    assert res["status"] == "SUCCESS", res.get("error_message")
    assert state["repair"] == 2  # 第一次异常未中断预算，第二次成功
    assert state["repair_prompts"] and "SEMANTIC_MISSING_DETAIL" in state["repair_prompts"][0]


async def test_message_idempotent_replay_returns_reply_and_domain_error_rejected(runtime_pg, seed_project):
    from reqradar.cognitive_rt.domain.principal import Principal
    from reqradar.cognitive_rt.conversation.runtime import ConversationRuntime
    from reqradar.cognitive_rt.conversation.dispatcher import ActionDispatcher

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        await db.commit()
        srow = await session_service.get_session_row(db, s["session_id"])

    async def fake_llm(**kw):
        if kw.get("task_role") == "conversation_intent":
            intent = fake_llm.next_intent
            return {"content": json.dumps({"intent": intent, "params": {}, "confidence": 0.95})}
        return {"content": "处理结果回复"}

    fake_llm.next_intent = "READ_ONLY_QUERY"
    rt = ConversationRuntime(llm_call=fake_llm, dispatcher=ActionDispatcher(), intent_agent_config={"system_prompt": "i"}, reply_agent_config={"system_prompt": "r"})
    principal = Principal(user_id="u-p9", project_id=project_id, roles=["owner"])

    async with factory() as db:
        r1 = await rt.handle_message(db, session_row=srow, content="问个问题", principal=principal, idempotency_key="K-rep")
        await db.commit()
        r2 = await rt.handle_message(db, session_row=srow, content="问个问题", principal=principal, idempotency_key="K-rep")
        await db.commit()
    assert (r1["assistant_message"] or {}).get("content") == "处理结果回复"
    assert r2["replayed"] is True and (r2["assistant_message"] or {}).get("content") == "处理结果回复"

    # 领域异常（已有活跃 Run 时再触发增量探索 → ActiveRunExistsError）不得抛出裸异常，返回受控拒绝与回复
    from reqradar.cognitive_rt.domain import run as run_service
    async with factory() as db:
        await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=_basic_snapshot())
        await db.commit()
    fake_llm.next_intent = "INCREMENTAL_EXPLORATION"
    async with factory() as db:
        r3 = await rt.handle_message(db, session_row=srow, content="再探索一下", principal=principal, idempotency_key="K-domain-err")
        await db.commit()
        r4 = await rt.handle_message(db, session_row=srow, content="再探索一下", principal=principal, idempotency_key="K-domain-err")
        await db.commit()
    assert r3["dispatch"]["status"] == "rejected" and r3["dispatch"]["error"]["code"] == "ACTIVE_RUN_EXISTS"
    assert r3["assistant_message"] is not None
    assert r4["replayed"] is True and r4["assistant_message"] is not None


def test_notification_ws_dev_secret_fallback_and_no_history_replay(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from reqradar.infrastructure.auth import create_jwt_token
    from services.api import analysis_notifications

    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.setenv("REQRADAR_ENV", "development")

    class _Resp:
        status_code = 200

        def json(self):
            return {"notifications": [{"notification_id": "old-1", "payload": {"x": 1}}]}

    class _Client:
        def __init__(self, *a, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return False
        async def get(self, *a, **kw): return _Resp()

    monkeypatch.setattr(analysis_notifications.httpx, "AsyncClient", _Client)
    app = FastAPI()
    app.include_router(analysis_notifications.build_notification_router(current_user_dep=lambda: {"user_id": "u-1"}))
    token = create_jwt_token("u-1", "u1", secret="dev-secret-not-for-production")
    with TestClient(app) as client:
        with client.websocket_connect(f"/api/v2/ws/notifications?token={token}") as ws:
            # 连接后不先推历史存量；第一条消息应为 ping 的 pong（旧实现会先推 notification 导致下一行解析出 notification）
            ws.send_text("ping")
            first = json.loads(ws.receive_text())
            assert first["type"] == "pong"


async def test_bff_sse_proxy_passes_follow_true(runtime_pg, seed_project, monkeypatch):
    from fastapi import FastAPI
    from fastapi.responses import StreamingResponse
    from services.api import analysis_proxy, analysis_sse

    captured = {}

    class _StreamResp:
        status_code = 200
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return False
        async def aiter_bytes(self):
            yield b"event: RUN_STATE\ndata: {}\n\n"

    class _Client:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return False
        def stream(self, method, url, params=None, headers=None):
            captured.update(params or {})
            return _StreamResp()

    project_id = await seed_project(runtime_pg["async_factory"])
    async with runtime_pg["async_factory"]() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        await db.commit()
        sid = s["session_id"]

    async def fake_session_project(user, session_id, write=False):
        return project_id

    monkeypatch.setattr(analysis_sse, "_session_project", fake_session_project)
    monkeypatch.setattr(analysis_sse.httpx, "AsyncClient", _Client)
    user = {"user_id": str(uuid4()), "is_superuser": True, "role": "admin"}
    app = FastAPI()
    app.include_router(analysis_sse.build_sse_router(current_user_dep=lambda: user))
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://bff")
    resp = await client.get(f"/api/v2/sessions/{sid}/conversation/stream")
    await resp.aclose()
    await client.aclose()
    assert resp.status_code == 200 and captured.get("follow") is True


async def test_resume_from_result_saved_checkpoint_skips_primary_and_no_duplicate_revision(runtime_pg, seed_project):
    from reqradar.cognitive_rt.domain import run as run_service
    from reqradar.cognitive_rt.domain.models import ArtifactRevision

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        snap = _basic_snapshot()
        run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=snap)
        rr = await run_service.save_run_result(db, run["id"], {"summary": "frozen-result", "conclusions": [{"statement": "c1"}]})
        await run_service.save_checkpoint(
            db, run["id"], stage="result_saved", state={"rounds": 2, "tool_calls": 0, "run_result_id": rr["id"]}, frozen_versions=snap,
        )
        row = await run_service.get_run_row(db, run["id"])
        row.rounds_used = 2
        row.lease_expires_at = None
        await db.commit()

    primary_calls = {"n": 0}
    base_llm = _fake_primary_and_report()

    async def counting_llm(**kw):
        if kw.get("task_role") == "primary_analysis":
            primary_calls["n"] += 1
        return await base_llm(**kw)

    res1 = await RunExecutor(factory, llm_call=counting_llm).execute(run["id"], resume=True)
    assert res1["status"] == "SUCCESS" and primary_calls["n"] == 0
    async with factory() as db:
        revs1 = (await db.execute(select(ArtifactRevision))).scalars().all()
        assert len(revs1) == 1

    # 已生成 Revision 后再次模拟崩溃恢复（幂等）：不追加新 Revision
    async with factory() as db:
        row = await run_service.get_run_row(db, run["id"])
        row.status = "RUNNING"
        row.lease_expires_at = None
        await db.commit()
    # 终态 Run 不在 execute 早退列表时（此处直接验证 _map_artifacts 幂等分支）：强制 resume 前将 run_result checkpoint 保留
    # execute 开头对 RUNNING 不早退，但 status 为 RUNNING 且无租约 → claim_run 允许；已存在 Revision 直接复用
    res2 = await RunExecutor(factory, llm_call=counting_llm).execute(run["id"], resume=True)
    assert res2["status"] == "SUCCESS"
    async with factory() as db:
        revs2 = (await db.execute(select(ArtifactRevision))).scalars().all()
        assert len(revs2) == 1


async def test_resume_from_result_saved_checkpoint_skips_primary_and_no_duplicate_revision(runtime_pg, seed_project):
    from reqradar.cognitive_rt.domain import run as run_service
    from reqradar.cognitive_rt.domain.models import ArtifactRevision

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-p9")
        snap = _basic_snapshot()
        run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=snap)
        rr = await run_service.save_run_result(db, run["id"], {"summary": "frozen-result", "conclusions": [{"statement": "c1"}]})
        await run_service.save_checkpoint(
            db, run["id"], stage="result_saved", state={"rounds": 2, "tool_calls": 0, "run_result_id": rr["id"]}, frozen_versions=snap,
        )
        row = await run_service.get_run_row(db, run["id"])
        row.rounds_used = 2
        row.lease_expires_at = None
        await db.commit()

    primary_calls = {"n": 0}
    base_llm = _fake_primary_and_report()

    async def counting_llm(**kw):
        if kw.get("task_role") == "primary_analysis":
            primary_calls["n"] += 1
        return await base_llm(**kw)

    res1 = await RunExecutor(factory, llm_call=counting_llm).execute(run["id"], resume=True)
    assert res1["status"] == "SUCCESS" and primary_calls["n"] == 0
    async with factory() as db:
        revs1 = (await db.execute(select(ArtifactRevision))).scalars().all()
        assert len(revs1) == 1

    # 已生成 Revision 后再次模拟崩溃恢复（幂等）：不追加新 Revision
    async with factory() as db:
        row = await run_service.get_run_row(db, run["id"])
        row.status = "RUNNING"
        row.lease_expires_at = None
        await db.commit()
    # 终态 Run 不在 execute 早退列表时（此处直接验证 _map_artifacts 幂等分支）：强制 resume 前将 run_result checkpoint 保留
    # execute 开头对 RUNNING 不早退，但 status 为 RUNNING 且无租约 → claim_run 允许；已存在 Revision 直接复用
    res2 = await RunExecutor(factory, llm_call=counting_llm).execute(run["id"], resume=True)
    assert res2["status"] == "SUCCESS"
    async with factory() as db:
        revs2 = (await db.execute(select(ArtifactRevision))).scalars().all()
        assert len(revs2) == 1


# ── UI 重构配套后端接口回归（跨项目列表、Conversation 自补齐、执行聚合、提名/Run 代理）─────────────


def _internal_headers(method: str, path: str, project_id: str = "p1") -> dict[str, str]:
    h = sign_principal(user_id="u1", project_id=project_id, roles=["owner"], method=method, path=path)
    h["X-Internal-API-Key"] = "dev-internal-key"
    return h


async def test_missing_conversation_self_heals_and_list_enriched(runtime_pg, seed_project, monkeypatch):
    from reqradar.cognitive_rt.domain import run as run_service
    from reqradar.cognitive_rt.domain import run as run_service
    from fastapi import FastAPI
    from reqradar.kernel.models import CognitiveSession
    from reqradar.cognitive_rt.domain.models import Artifact, ArtifactRevision, Run
    from reqradar.cognitive_rt.runtime import analysis_router

    monkeypatch.setenv("PRINCIPAL_SIGNING_KEY", "dev-internal-key")
    monkeypatch.setenv("INTERNAL_API_KEY", "dev-internal-key")
    factory = runtime_pg["async_factory"]
    pid1 = await seed_project(factory, "项目一")
    pid2 = await seed_project(factory, "项目二")

    async with factory() as db:
        # 直接插入无 Conversation 的历史兼容 Session
        sid_orphan = uuid4()
        db.add(CognitiveSession(
            session_id=sid_orphan, project_id=UUID(pid1), status="ACTIVE", title="历史导入的支付对账需求",
            config={"input_snapshot": {"requirement_text": "支付对账差异自动核销规则", "depth": "standard"}},
            schema_version="v1",
        ))
        await db.commit()

        # 第二个项目：完整会话 + Run + Report PASS Revision
        s2 = await session_service.create_session(db, project_id=pid2, user_id="u1", input_snapshot={"requirement_text": "订单导出权限治理"}, title=None)
        await db.commit()
        r2 = await run_service.create_run(db, session_id=s2["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=_basic_snapshot())
        rrow = await run_service.get_run_row(db, r2["id"])
        rrow.status = "SUCCESS"
        rrow.rounds_used = 3
        rrow.tool_calls_used = 4
        art = Artifact(session_id=UUID(s2["session_id"]), artifact_type="REPORT", status="ACTIVE")
        db.add(art)
        await db.flush()
        rev = ArtifactRevision(
            id=uuid4(), artifact_id=art.id, revision_no=2, content=_report_markdown(),
            quality_status="PASS", validation_status="VALID", template_key="REQUIREMENT_ANALYSIS", template_version="v1",
        )
        db.add(rev)
        await db.flush()
        art.current_revision_id = rev.id
        await db.commit()

    app = FastAPI()
    app.state.db_session_factory = factory
    app.include_router(analysis_router.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://internal") as client:
        # 1. 缺 Conversation 的会话不再 404，自动补齐且后续消息接口可用
        get_path = f"/internal/v2/analysis/sessions/{sid_orphan}"
        res = await client.get(get_path, headers=_internal_headers("GET", get_path, pid1))
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["conversation"]["session_id"] == str(sid_orphan)
        assert body["input_snapshot"]["requirement_text"] == "支付对账差异自动核销规则"
        msg_path = f"/internal/v2/analysis/sessions/{sid_orphan}/conversation/messages"
        mres = await client.get(msg_path, headers=_internal_headers("GET", msg_path, pid1))
        assert mres.status_code == 200 and mres.json()["messages"] == []

        # 2. 列表 q 搜索、title 兜底与 Report/最新 Run 摘要批量挂载
        list_path = "/internal/v2/analysis/sessions"
        l1 = await client.get(list_path, params={"project_id": pid1, "q": "对账差异"}, headers=_internal_headers("GET", list_path, pid1))
        assert l1.status_code == 200 and l1.json()["total"] == 1
        l2 = await client.get(list_path, params={"project_id": pid2}, headers=_internal_headers("GET", list_path, pid2))
        item2 = l2.json()["sessions"][0]
        assert item2["title"] and item2["title"] != "未命名分析"
        assert item2["latest_run"]["status"] == "SUCCESS" and item2["latest_run"]["rounds_used"] == 3
        assert item2["report_summary"]["revision_no"] == 2 and item2["report_summary"]["quality_status"] == "PASS"


async def test_execution_summary_aggregates_tokens_cost_tools_and_checkpoints(runtime_pg, seed_project, monkeypatch):
    from reqradar.cognitive_rt.domain import run as run_service
    from reqradar.cognitive_rt.domain import run as run_service
    from fastapi import FastAPI
    from reqradar.cognitive_rt.domain.models import RunCheckpoint, ToolExecution
    from reqradar.cognitive_rt.runtime import analysis_router
    from reqradar.kernel.models import AnalysisRunRecord, LLMCallRecord

    monkeypatch.setenv("PRINCIPAL_SIGNING_KEY", "dev-internal-key")
    monkeypatch.setenv("INTERNAL_API_KEY", "dev-internal-key")
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)

    async with factory() as db:
        s = await session_service.create_session(db, project_id=pid, user_id="u1")
        sid = UUID(s["session_id"])
        run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=_basic_snapshot())
        rid = UUID(run["id"])
        db.add(ToolExecution(run_id=rid, session_id=sid, tool_name="search_code", tool_tier="Read", status="success", duration_ms=45, arguments={"q": "login"}, summary="命中 3 处"))
        db.add(RunCheckpoint(id=uuid4(), run_id=rid, version=1, stage="result_saved", state={"rounds": 2, "tool_calls": 1, "last_summary": "找到登录模块"}))
        llm_rid = uuid4()
        db.add(AnalysisRunRecord(run_id=llm_rid, session_id=sid, task_type="primary_analysis", status="succeeded"))
        db.add(LLMCallRecord(
            run_id=llm_rid, session_id=sid, task_type="primary_analysis", requested_model_id="qwen-test",
            usage={"input_tokens": 120, "output_tokens": 80, "total_tokens": 200}, currency="CNY", total_cost=0.012, cost_source="estimated",
        ))
        await db.commit()

    app = FastAPI()
    app.state.db_session_factory = factory
    app.include_router(analysis_router.router)
    path = f"/internal/v2/analysis/sessions/{s['session_id']}/execution-summary"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://internal") as client:
        res = await client.get(path, headers=_internal_headers("GET", path, pid))
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["usage"]["recorded"] is True and data["usage"]["total_tokens"] == 200 and data["usage"]["call_count"] == 1
    assert abs(data["usage"]["cost_total"]["CNY"]["estimated"] - 0.012) < 1e-6
    assert data["tools"][0]["tool_name"] == "search_code" and data["tools"][0]["tool_tier"] == "Read"
    assert data["checkpoints"][0]["summary"]["rounds"] == 2


async def test_bff_admin_cross_project_list_and_run_cancel_proxy(runtime_pg, seed_project, monkeypatch):
    from fastapi import FastAPI
    from services.api import analysis_proxy

    factory = runtime_pg["async_factory"]
    pid1 = await seed_project(factory, "跨项目A")
    pid2 = await seed_project(factory, "跨项目B")

    async def db_dep():
        async with factory() as db:
            yield db

    admin = {"user_id": "u-admin", "username": "admin", "is_superuser": True, "role": "admin"}
    app = FastAPI()
    app.include_router(analysis_proxy.build_analysis_router(current_user_dep=lambda: admin, db_session_dep=db_dep))

    calls = []

    async def fake_call(method, path, **kwargs):
        calls.append((method, kwargs.get("internal_path"), kwargs.get("params")))
        pid = (kwargs.get("params") or {}).get("project_id")
        if kwargs.get("internal_path", "").endswith("/cancel"):
            return 200, {"id": kwargs["internal_path"].split("/")[-2], "status": "CANCELLED"}
        if pid in (pid1, pid2):
            return 200, {"sessions": [{"session_id": f"s-{pid[:4]}", "project_id": pid, "created_at": f"2027-01-01T0{1 if pid==pid1 else 2}:00:00Z"}], "total": 1}
        return 200, {"sessions": [], "total": 0}

    async def fake_sess_project(user, sid, *, write=False):
        return pid1

    monkeypatch.setattr(analysis_proxy, "_call", fake_call)
    monkeypatch.setattr(analysis_proxy, "_session_project", fake_sess_project)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://bff") as client:
        # admin 不传 project_id 不再返回空，而是跨全部活跃项目合并
        res = await client.get("/api/v2/analysis/sessions?limit=20")
        assert res.status_code == 200
        assert res.json()["total"] == 2 and len(res.json()["sessions"]) == 2
        assert "q" not in calls[0][2]  # 空 q 不传给下游

        # 取消单个 Run 代理
        cres = await client.post(f"/api/v2/analysis/sessions/{uuid4()}/runs/{uuid4()}/cancel")
        assert cres.status_code == 200 and cres.json()["status"] == "CANCELLED"


async def test_tool_output_evidence_matches_pg_check_constraints_and_long_text(runtime_pg, seed_project, monkeypatch):
    from reqradar.cognitive_rt.domain import run as run_service
    from reqradar.cognitive_rt.domain import run as run_service
    """回归：工具输出写 EvidenceRecord 必须满足真实 PG 的 type/status/source_context_kind CHECK 与 >200 字符长度。"""
    from sqlalchemy.exc import DataError
    from reqradar.cognitive_rt.domain.models import RunCheckpoint
    from reqradar.cognitive_rt.harness import input_snapshot as input_snapshot_service
    from reqradar.cognitive_rt.harness.run_executor import _format_exec_error

    async def fake_cog(pid):
        return 0
    monkeypatch.setattr(input_snapshot_service, "fetch_cognition_version", fake_cog)
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    snap = _basic_snapshot()
    snap["effective_tools"] = ["read_file"]
    snap["tool_manifest"] = {"read_file": {"name": "read_file", "tier": "Read"}}
    long_text = "代码段内容 " * 1400  # > 200 字符（远超旧 varchar(200)，< 20000）

    async def fake_tool(name, args, effective, **kw):
        return {"ok": True, "content": long_text}

    calls = {"primary": 0}

    async def fake_llm(**kw):
        role = kw.get("task_role")
        if role == "primary_analysis":
            calls["primary"] += 1
            if calls["primary"] == 1:
                return {"content": "", "tool_calls": [{"id": "tc-long-1", "name": "read_file", "arguments": {"path": "a.py"}}]}
            return {"content": json.dumps({"summary": "ok", "conclusions": [{"statement": "已读取"}], "evidence_ids": []})}
        if role == "report_generation":
            key, version = _template_pair(kw.get("messages") or [])
            return {"content": _report_markdown(key, version)}
        return {"content": '{"status":"PASS","findings":[]}'}

    async with factory() as db:
        s = await session_service.create_session(db, project_id=pid, user_id="u1")
        run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=snap)
        await db.commit()

    res = await RunExecutor(factory, llm_call=fake_llm, tool_executor=fake_tool).execute(run["id"])
    assert res["status"] == "SUCCESS", res.get("error_message")
    async with factory() as db:
        evs = (await db.execute(select(EvidenceRecord).where(EvidenceRecord.session_id == UUID(s["session_id"])))).scalars().all()
        assert len(evs) == 1
        ev = evs[0]
        # 严格对齐线上 PG CHECK 约束（防止 SQLite 不校验 CHECK 导致回归漏检）
        assert ev.type in ("code_evidence", "requirement_ref", "architecture_doc", "git_history", "memory_ref", "tool_output", "inference", "constraint", "risk_indicator", "verification_result")
        assert ev.status in ("discovered", "verified", "challenged", "superseded", "deprecated")
        assert ev.source_context_kind in ("SOURCE_CODE", "REQUIREMENT", "ARCH_DOC", "GIT_HISTORY", "MEMORY", "INFERRED_KNOWLEDGE", "TOOL")
        assert len(ev.content) > 5000
        tools = (await db.execute(select(__import__("reqradar.cognitive_rt.domain.models", fromlist=["ToolExecution"]).ToolExecution))).scalars().all()
        assert len(tools) == 1  # 同一事务不再因 EvidenceRecord 失败而整体回滚

    code, msg = _format_exec_error(DataError("SELECT 1", {}, Exception("value too long for type character varying(200)")))
    assert code == "DataError" and msg == "value too long for type character varying(200)"


async def test_tool_output_evidence_matches_pg_check_constraints_and_long_text(runtime_pg, seed_project, monkeypatch):
    from reqradar.cognitive_rt.domain import run as run_service
    from reqradar.cognitive_rt.domain import run as run_service
    """回归：工具输出写 EvidenceRecord 必须满足真实 PG 的 type/status/source_context_kind CHECK 与 >200 字符长度。"""
    from sqlalchemy.exc import DataError
    from reqradar.cognitive_rt.domain.models import RunCheckpoint
    from reqradar.cognitive_rt.harness import input_snapshot as input_snapshot_service
    from reqradar.cognitive_rt.harness.run_executor import _format_exec_error

    async def fake_cog(pid):
        return 0
    monkeypatch.setattr(input_snapshot_service, "fetch_cognition_version", fake_cog)
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    snap = _basic_snapshot()
    snap["effective_tools"] = ["read_file"]
    snap["tool_manifest"] = {"read_file": {"name": "read_file", "tier": "Read"}}
    long_text = "代码段内容 " * 1400  # > 200 字符（远超旧 varchar(200)，< 20000）

    async def fake_tool(name, args, effective, **kw):
        return {"ok": True, "content": long_text}

    calls = {"primary": 0}

    async def fake_llm(**kw):
        role = kw.get("task_role")
        if role == "primary_analysis":
            calls["primary"] += 1
            if calls["primary"] == 1:
                return {"content": "", "tool_calls": [{"id": "tc-long-1", "name": "read_file", "arguments": {"path": "a.py"}}]}
            return {"content": json.dumps({"summary": "ok", "conclusions": [{"statement": "已读取"}], "evidence_ids": []})}
        if role == "report_generation":
            key, version = _template_pair(kw.get("messages") or [])
            return {"content": _report_markdown(key, version)}
        return {"content": '{"status":"PASS","findings":[]}'}

    async with factory() as db:
        s = await session_service.create_session(db, project_id=pid, user_id="u1")
        run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS", profile_snapshot=snap)
        await db.commit()

    res = await RunExecutor(factory, llm_call=fake_llm, tool_executor=fake_tool).execute(run["id"])
    assert res["status"] == "SUCCESS", res.get("error_message")
    async with factory() as db:
        evs = (await db.execute(select(EvidenceRecord).where(EvidenceRecord.session_id == UUID(s["session_id"])))).scalars().all()
        assert len(evs) == 1
        ev = evs[0]
        # 严格对齐线上 PG CHECK 约束（防止 SQLite 不校验 CHECK 导致回归漏检）
        assert ev.type in ("code_evidence", "requirement_ref", "architecture_doc", "git_history", "memory_ref", "tool_output", "inference", "constraint", "risk_indicator", "verification_result")
        assert ev.status in ("discovered", "verified", "challenged", "superseded", "deprecated")
        assert ev.source_context_kind in ("SOURCE_CODE", "REQUIREMENT", "ARCH_DOC", "GIT_HISTORY", "MEMORY", "INFERRED_KNOWLEDGE", "TOOL")
        assert len(ev.content) > 5000
        tools = (await db.execute(select(__import__("reqradar.cognitive_rt.domain.models", fromlist=["ToolExecution"]).ToolExecution))).scalars().all()
        assert len(tools) == 1  # 同一事务不再因 EvidenceRecord 失败而整体回滚

    code, msg = _format_exec_error(DataError("SELECT 1", {}, Exception("value too long for type character varying(200)")))
    assert code == "DataError" and msg == "value too long for type character varying(200)"
