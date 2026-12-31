"""真实模型组合验证脚本（不打印任何密钥；结果输出 JSON，可用于验收报告）。

用法：python scripts/verify_analysis_models.py
环境：读取仓库 .env 中 LLM_* 配置（当前环境为 MiniMax-M3.1-Flash）。
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def _load_env() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def _extract_json(text: str) -> dict:
    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`").strip()
        if raw.lower().startswith("json"):
            raw = raw[4:].strip()
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {"value": data}
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(raw[start : end + 1])
                return data if isinstance(data, dict) else {"value": data}
            except json.JSONDecodeError:
                pass
    return {"_raw": raw[:500]}


async def _seed_roles(factory):
    from reqradar.cognitive_rt.artifacts import template_registry
    from reqradar.cognitive_rt.harness.budgets import resolve_budget
    from reqradar.cognitive_rt.prompts.assembler import PromptAssembler
    from reqradar.kernel.models import Agent, AgentProfile, LLMModel, LLMProvider
    from reqradar.llm import roles as llm_roles

    async with factory() as db:
        provider = LLMProvider(key="real-provider", name="Real", base_url=os.environ.get("LLM_BASE_URL", ""), enabled=True)
        db.add(provider)
        await db.flush()
        model = LLMModel(
            key="real-model", provider_id=provider.id, name=os.environ.get("LLM_MODEL", "model"),
            model_id=os.environ.get("LLM_MODEL", "model"),
            capabilities={"supports_tool_calling": True, "context_window": 128000, "structured_output_kind": "prompt_json"},
            enabled=True,
        )
        db.add(model)
        await db.flush()
        profile = AgentProfile(
            id=uuid4(), key="real-primary-profile", name="Real Primary",
            primary_model_id=model.id, params={}, budget={}, retry_policy={}, version=1, enabled=True,
        )
        db.add(profile)
        await db.flush()
        primary = Agent(
            id=uuid4(), key="primary_analysis", name="Primary", role="primary_analysis", model_role="primary",
            system_prompt="你是严谨的需求分析主 Agent，只输出结构化分析结论 JSON。",
            profile_id=profile.id, context_config={}, tools=["read_file", "search_code"], tools_mode="intersect",
            run_params={"default": {"max_rounds": 30}}, output_constraints={}, allowed_override_fields=[], version=1, enabled=True,
        )
        review = Agent(
            id=uuid4(), key="review_quality", name="Review", role="review_quality", model_role="review",
            system_prompt="你是独立质量审查者 review_quality；独立审查结论质量，输出严格 JSON 审查结果。",
            profile_id=None, context_config={}, tools=[], tools_mode="intersect",
            run_params={}, output_constraints={}, allowed_override_fields=[], version=1, enabled=True,
        )
        db.add_all([primary, review])
        await db.commit()

    review_resolved = None
    async with factory() as db:
        review_resolved = await llm_roles.resolve_role_config(db, "review_quality")
    template = template_registry.resolve_template_for_run("FULL_ANALYSIS", {})
    assembled_primary = PromptAssembler().assemble(
        task_role="primary_analysis",
        agent_config={"system_prompt": primary.system_prompt, "context_config": {}},
        effective_tools=["read_file", "search_code"],
        template=template,
        dynamic_context={"requirement_text": "登录改造：增加邮箱登录校验与连续失败次数限制", "round": 1, "budget": resolve_budget("FULL_ANALYSIS")},
    )
    return review_resolved, template, assembled_primary


async def main() -> None:
    _load_env()
    from reqradar.cognitive_rt.cognition.llm_client import LiteLLMClient
    from reqradar.cognitive_rt.conversation.intent_schema import parse_intent_response
    from reqradar.cognitive_rt.domain import session as session_service
    from reqradar.cognitive_rt.domain import run as run_service
    from reqradar.cognitive_rt.harness.run_executor import RunExecutor
    from reqradar.cognitive_rt.prompts.assembler import PromptAssembler
    from reqradar.cognitive_rt.artifacts import frontmatter
    from reqradar.llm import roles as llm_roles
    from reqradar.kernel.database import Base, create_engine, create_session_factory
    import reqradar.kernel.models  # noqa: F401
    import reqradar.cognitive_rt.domain.models  # noqa: F401

    configured_model = os.environ.get("LLM_MODEL", "")
    base_url = os.environ.get("LLM_BASE_URL", "")
    client = LiteLLMClient(timeout=90, max_retries=1)
    matrix: list[dict] = []

    async def real_call(messages: list[dict], max_tokens: int = 512) -> str:
        text = await client.complete(messages, max_tokens=max_tokens, temperature=0)
        return str(text or "")

    tmpdir = tempfile.mkdtemp(prefix="reqradar-real-")
    engine = create_engine(f"sqlite+aiosqlite:///{tmpdir}/real.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = create_session_factory(engine)
    review_resolved, template, assembled_primary = await _seed_roles(factory)

    # 1) primary_analysis 真实调用（通过 RunExecutor 完整链路：run_result + REPORT Revision）
    project_id = str(uuid4())
    from reqradar.kernel.models import Project
    async with factory() as db:
        db.add(Project(id=__import__("uuid").UUID(project_id), name="real-matrix", source_type="empty", status="ready"))
        await db.commit()
    async with factory() as db:
        sess = await session_service.create_session(db, project_id=project_id, user_id="u-real")
        await db.commit()

    async def primary_llm_call(messages, **kwargs):
        text = await real_call(messages, max_tokens=900)
        return {"content": text}

    async with factory() as db:
        run = await run_service.create_run(
            db, session_id=sess["session_id"], run_type="FULL_ANALYSIS",
            profile_snapshot={
                "assembler_version": "a1",
                "agents": {"primary_analysis": {"system_prompt": "你是严谨的需求分析主 Agent，只输出结构化分析结论 JSON。", "tools": ["read_file", "search_code"]}},
                "effective_tools": ["read_file", "search_code"],
                "template": template,
            },
        )
        await db.commit()
    result = await RunExecutor(factory, llm_call=primary_llm_call).execute(run["id"])
    async with factory() as db:
        from sqlalchemy import select
        from reqradar.cognitive_rt.domain.models import ArtifactRevision, RunResult
        rr = (await db.execute(select(RunResult))).scalars().first()
        rev = (await db.execute(select(ArtifactRevision))).scalars().first()
    matrix.append({
        "role": "primary", "task_role": "primary_analysis", "model": configured_model,
        "scenario": "FULL_ANALYSIS structured run_result + report revision",
        "result": "PASS" if result.get("status") == "SUCCESS" and rr is not None and rev is not None else "FAIL",
        "detail": {"run_status": result.get("status"), "run_result_keys": sorted((rr.content or {}).keys()) if rr else [], "revision": bool(rev)},
    })

    # 2) report_generation 真实调用（Markdown + Frontmatter）
    assembled_report = PromptAssembler().assemble(
        task_role="report_generation",
        agent_config={"system_prompt": "根据冻结 run_result 生成 Markdown+Frontmatter 报告；Frontmatter 需含 template_key/template_version/title/status/evidence_ids。"},
        effective_tools=[],
        template=template,
        dynamic_context={"run_result": (rr.content if rr else {}), "evidence_ids": ["ev-real-1"], "response_language": "zh-CN"},
    )
    report_text = await real_call(assembled_report.messages, max_tokens=1200)
    report_ok = False
    report_detail: dict = {}
    try:
        parsed = frontmatter.normalize_revision(report_text, template)
        report_ok = True
        report_detail = {"has_frontmatter": True, "sections": parsed["sections"], "stats": parsed["stats"]}
    except Exception as exc:  # noqa: BLE001
        report_detail = {"error": str(exc)[:200], "preview": report_text[:200]}
    matrix.append({
        "role": "report", "task_role": "report_generation", "model": configured_model,
        "scenario": "Markdown+Frontmatter report generation", "result": "PASS" if report_ok else "PARTIAL",
        "detail": report_detail,
    })

    # 3) review_quality 独立审查 + review 未配置回退 primary 模型配置
    assembled_review = PromptAssembler().assemble(
        task_role="review_quality",
        agent_config={"system_prompt": "你是独立质量审查者 review_quality；只输出 JSON：{\"status\":\"PASS|WARN|FAIL\",\"findings\":[]}。"},
        effective_tools=[], template=template,
        dynamic_context={"revision_content": (rev.content if rev else report_text), "checks": ["证据支撑", "结论清晰", "遗漏", "风险"]},
    )
    review_text = await real_call(assembled_review.messages, max_tokens=1600)
    review_json = _extract_json(review_text)
    review_ok = review_json.get("status") in ("PASS", "WARN", "FAIL")
    matrix.append({
        "role": "review", "task_role": "review_quality", "model": configured_model,
        "scenario": "independent review_quality prompt with review->primary fallback",
        "result": "PASS" if review_ok and review_resolved and review_resolved.get("model_role") == "primary" else "FAIL",
        "detail": {
            "fallback_model_role": review_resolved.get("model_role") if review_resolved else None,
            "fallback_from": review_resolved.get("model_role_fallback_from") if review_resolved else None,
            "prompt_preserved": bool(review_resolved and "review_quality" in (review_resolved.get("agent") or {}).get("system_prompt", "")),
            "review_status": review_json.get("status"),
        },
    })

    # 4) conversation_intent / conversation_reply 两步真实调用
    assembled_intent = PromptAssembler().assemble(
        task_role="conversation_intent",
        agent_config={"system_prompt": "识别用户意图并只输出严格 JSON：intent/params/confidence。"},
        effective_tools=[],
        dynamic_context={"user_message": "请补充调查 auth 模块"},
    )
    intent_text = await real_call(assembled_intent.messages, max_tokens=200)
    intent_ok = False
    intent_detail: dict = {}
    try:
        intent = parse_intent_response(intent_text)
        intent_ok = True
        intent_detail = {"intent": intent.intent, "confidence": intent.confidence}
    except Exception as exc:  # noqa: BLE001
        intent_detail = {"error": str(exc)[:200], "preview": intent_text[:200]}
    matrix.append({
        "role": "conversation", "task_role": "conversation_intent", "model": configured_model,
        "scenario": "two-step intent strict JSON", "result": "PASS" if intent_ok else "FAIL", "detail": intent_detail,
    })

    assembled_reply = PromptAssembler().assemble(
        task_role="conversation_reply",
        agent_config={"system_prompt": "基于后端执行结果简洁回复用户。"},
        effective_tools=[],
        dynamic_context={"user_message": "请补充调查 auth 模块", "dispatch_result": {"status": "executed", "operation_id": "run:demo"}},
    )
    reply_text = await real_call(assembled_reply.messages, max_tokens=250)
    matrix.append({
        "role": "conversation", "task_role": "conversation_reply", "model": configured_model,
        "scenario": "two-step natural reply", "result": "PASS" if len(reply_text.strip()) > 0 else "FAIL",
        "detail": {"reply_chars": len(reply_text.strip())},
    })

    # 5) auxiliary_retrieval 真实调用
    assembled_aux = PromptAssembler().assemble(
        task_role="auxiliary_retrieval",
        agent_config={"system_prompt": "生成简洁检索 Query。"},
        effective_tools=[], dynamic_context={"requirement_text": "登录改造 邮箱校验"},
    )
    aux_text = await real_call(assembled_aux.messages, max_tokens=120)
    matrix.append({
        "role": "auxiliary", "task_role": "auxiliary_retrieval", "model": configured_model,
        "scenario": "auxiliary retrieval query", "result": "PASS" if len(aux_text.strip()) > 0 else "FAIL",
        "detail": {"query_chars": len(aux_text.strip())},
    })

    # 6) 能力不足降级拒绝（确定性与既有 Runtime 单测覆盖，无需真实调用）
    ok, reason = llm_roles.model_meets_requirements(
        {"supports_tool_calling": False, "context_window": 8000},
        llm_roles.role_capability_requirements("primary_analysis"),
    )
    matrix.append({
        "role": "primary/fallback", "task_role": "primary_analysis", "model": configured_model,
        "scenario": "capability-insufficient fallback refused", "result": "PASS" if not ok else "FAIL",
        "detail": {"reason": reason},
    })

    # 7) 需求中列出的其他组合模型检查（只报告是否配置，不打印密钥）
    requested = ["qwen4-max", "decision-model", "glm-5.4", "deepseek-v4.1-flash-1214", "deepseek-v4.1-flash-1017", "kimi-k3.1-pro", "qwen4-35b-a3b"]
    env_model_text = json.dumps({k: v for k, v in os.environ.items() if k.startswith("LLM_") and "KEY" not in k and "MASTER" not in k}, ensure_ascii=False)
    for name in requested:
        matrix.append({
            "role": "model-config-check", "task_role": "-", "model": name,
            "scenario": "requested combination model availability",
            "result": "CONFIGURED" if name in env_model_text else "NOT_CONFIGURED",
            "detail": {"note": "当前环境 .env 仅配置单一默认 LLM_MODEL；未配置的百炼模型未发起调用（不伪造结果）"},
        })

    await client.close()
    await engine.dispose()
    output = {
        "configured_default_model": configured_model,
        "configured_base_url": base_url,
        "bailian_configured": "dashscope" in base_url.lower() or "aliyuncs" in base_url.lower(),
        "matrix": matrix,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
