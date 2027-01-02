"""五模型角色与任务 Agent 绑定解析（复用现有 Agent/Profile/Model，不新增能力表）。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.domain.enums import TASK_ROLE_MODEL_ROLE, normalize_task_role
from reqradar.kernel.models import Agent, AgentProfile, LLMModel

MODEL_ROLES = ("primary", "auxiliary", "report", "conversation", "review")
TASK_ROLES = (
    "primary_analysis",
    "report_generation",
    "review_quality",
    "conversation_intent",
    "conversation_reply",
    "auxiliary_retrieval",
    "auxiliary_summary",
    "auxiliary_wiki",
)


DEFAULT_TASK_PROMPTS: dict[str, str] = {
    "primary_analysis": "你是严谨的需求分析主 Agent。基于给定需求、项目认知与工具结果输出结构化分析结论 JSON，所有结论必须引用稳定 evidence_id，不得编造证据或直接输出最终 Markdown。",
    "report_generation": "你是报告生成 Agent。仅依据冻结的 run_result 与模板版本生成符合 Frontmatter 契约与必需章节的 Markdown 报告，不得新增未引用证据或修改结论事实。",
    "review_quality": "你是独立质量审查者（review_quality）。使用独立审查标准检查 Revision 的需求目标理解、范围明确性、结论证据支撑、遗漏、风险与矛盾，只输出严格 JSON 审查结果。",
    "conversation_intent": "你是对话意图识别 Agent。只输出严格 JSON：intent、params、confidence；低置信度不要臆造写操作或创建 Run。",
    "conversation_reply": "你是对话回复 Agent。基于系统执行结果与上下文摘要生成简洁准确的中文回复或操作卡片说明，不虚构执行结果。",
    "auxiliary_retrieval": "你是检索辅助 Agent。仅生成用于项目知识与证据检索的关键词或查询，不编造事实。",
    "auxiliary_summary": "你是摘要辅助 Agent。仅对给定内容做忠实摘要，不引入新事实。",
    "auxiliary_wiki": "你是 Wiki 整理辅助 Agent。仅依据给定 Session 证据整理记忆条目，不将假设表述为确定事实。",
}
SYNTHETIC_NO_TOOL_ROLES = frozenset({
    "report_generation", "review_quality", "conversation_intent",
    "conversation_reply", "auxiliary_summary", "auxiliary_wiki",
})


def _agent_config(row: Agent) -> dict[str, Any]:
    return {
        "agent_id": str(row.id),
        "agent_key": row.key,
        "agent_version": row.version,
        "role": row.role,
        "model_role": row.model_role,
        "system_prompt": row.system_prompt,
        "profile_id": str(row.profile_id) if row.profile_id else None,
        "tools": list(row.tools or []),
        "run_params": dict(row.run_params or {}),
        "context_config": dict(row.context_config or {}),
        "output_constraints": dict(row.output_constraints or {}),
    }


async def resolve_task_agent(
    db: AsyncSession,
    task_role: str,
    *,
    allow_default_fallback: bool = True,
) -> dict[str, Any] | None:
    """按任务角色解析 Agent；旧 requirement_analysis 自动别名。"""
    role = normalize_task_role(task_role) or task_role
    role_candidates = [role]
    if role == "primary_analysis":
        role_candidates.append("requirement_analysis")
    row = (
        await db.execute(
            select(Agent)
            .where(Agent.role.in_(role_candidates), Agent.deleted_at.is_(None), Agent.enabled.is_(True))
            .order_by(Agent.created_at.asc())
        )
    ).scalars().first()
    if row is None:
        row = (
            await db.execute(
                select(Agent).where(Agent.key == role, Agent.deleted_at.is_(None), Agent.enabled.is_(True))
            )
        ).scalar_one_or_none()
    if row is None and allow_default_fallback:
        row = (
            await db.execute(
                select(Agent).where(Agent.key == "default", Agent.deleted_at.is_(None), Agent.enabled.is_(True))
            )
        ).scalar_one_or_none()
    if row is None:
        return None
    cfg = _agent_config(row)
    if not cfg.get("model_role"):
        cfg["model_role"] = TASK_ROLE_MODEL_ROLE.get(role)
    # 仅存在 default 兜底 Agent 时，按任务角色补齐独立提示词与工具边界，避免报告/审查/对话复用主分析提示词。
    if row.key == "default" and role != "primary_analysis":
        cfg["role"] = role
        cfg["system_prompt"] = DEFAULT_TASK_PROMPTS.get(role, cfg.get("system_prompt") or "")
        cfg["tools"] = [] if role in SYNTHETIC_NO_TOOL_ROLES else cfg.get("tools") or []
    elif role == "primary_analysis" and not str(cfg.get("system_prompt") or "").strip():
        cfg["system_prompt"] = DEFAULT_TASK_PROMPTS.get("primary_analysis", "")
    return cfg


async def resolve_profile(db: AsyncSession, profile_id: Any) -> dict[str, Any] | None:
    if not profile_id:
        return None
    from uuid import UUID

    try:
        pid = profile_id if isinstance(profile_id, UUID) else UUID(str(profile_id))
    except (ValueError, TypeError):
        return None
    row = await db.get(AgentProfile, pid)
    if row is None or row.deleted_at is not None or not row.enabled:
        return None
    primary = await db.get(LLMModel, row.primary_model_id) if row.primary_model_id else None
    fallback = await db.get(LLMModel, row.fallback_model_id) if row.fallback_model_id else None
    return {
        "profile_id": str(row.id),
        "profile_key": row.key,
        "profile_version": row.version,
        "primary_model_id": str(row.primary_model_id) if row.primary_model_id else None,
        "fallback_model_id": str(row.fallback_model_id) if row.fallback_model_id else None,
        "primary_model_key": primary.key if primary else None,
        "primary_model_name": primary.model_id if primary else None,
        "primary_capabilities": dict(primary.capabilities or {}) if primary else {},
        "fallback_model_key": fallback.key if fallback else None,
        "fallback_capabilities": dict(fallback.capabilities or {}) if fallback else {},
        "params": dict(row.params or {}),
        "budget": dict(row.budget or {}),
        "timeout_ms": row.timeout_ms,
        "retry_policy": dict(row.retry_policy or {}),
    }


async def resolve_role_config(
    db: AsyncSession,
    task_role: str,
    *,
    fallback_primary_for_review: bool = True,
) -> dict[str, Any] | None:
    """解析任务 Agent + 模型角色配置；review 未配置时回退 primary 模型配置但保留任务 Agent 提示词。"""
    task_role = normalize_task_role(task_role) or task_role
    # review 必须独立解析并单独处理回退，不能直接回退 default 主分析 Agent；其余任务角色允许 default 兜底。
    agent_cfg = await resolve_task_agent(
        db, task_role, allow_default_fallback=(task_role != "review_quality")
    )
    fallback_from = None
    resolved_model_role = None
    if agent_cfg is not None:
        resolved_model_role = agent_cfg.get("model_role") or TASK_ROLE_MODEL_ROLE.get(task_role)
    if task_role == "review_quality" and fallback_primary_for_review:
        review_configured = bool(agent_cfg and agent_cfg.get("model_role") == "review" and agent_cfg.get("profile_id"))
        if not review_configured:
            primary_agent = await resolve_task_agent(db, "primary_analysis", allow_default_fallback=True)
            if agent_cfg is None:
                agent_cfg = {
                    "role": "review_quality",
                    "model_role": "primary",
                    "system_prompt": DEFAULT_TASK_PROMPTS["review_quality"],
                    "tools": [],
                    "run_params": {},
                    "context_config": {},
                    "profile_id": primary_agent.get("profile_id") if primary_agent else None,
                }
            if primary_agent is not None:
                agent_cfg = dict(agent_cfg)
                agent_cfg["profile_id"] = agent_cfg.get("profile_id") or primary_agent.get("profile_id")
                if not agent_cfg.get("model_role") or agent_cfg.get("model_role") == "review":
                    agent_cfg["model_role"] = "primary"
            fallback_from = "review" if resolved_model_role == "review" or resolved_model_role is None else resolved_model_role
            resolved_model_role = "primary"
    if agent_cfg is None:
        return None
    profile = await resolve_profile(db, agent_cfg.get("profile_id"))
    return {
        "task_role": task_role,
        "agent": agent_cfg,
        "agent_key": agent_cfg.get("agent_key"),
        "agent_version": agent_cfg.get("agent_version"),
        "model_role": resolved_model_role,
        "requested_model_role": TASK_ROLE_MODEL_ROLE.get(task_role),
        "model_role_fallback_from": fallback_from,
        "profile": profile,
        "profile_id": profile.get("profile_id") if profile else None,
        "profile_version": profile.get("profile_version") if profile else None,
    }


def role_capability_requirements(task_role: str) -> dict[str, Any]:
    """任务角色最低能力要求（读 llm_model.capabilities）。"""
    if task_role in ("primary_analysis",):
        return {"supports_tool_calling": True, "min_context_window": 16000}
    if task_role in ("report_generation", "conversation_reply", "auxiliary_summary", "auxiliary_wiki"):
        return {"supports_tool_calling": False}
    if task_role in ("review_quality", "conversation_intent", "auxiliary_retrieval"):
        return {"supports_tool_calling": False, "min_context_window": 8000}
    return {}


def model_meets_requirements(capabilities: dict[str, Any] | None, requirements: dict[str, Any]) -> tuple[bool, str | None]:
    caps = dict(capabilities or {})
    if requirements.get("supports_tool_calling") and not bool(caps.get("supports_tool_calling")):
        return False, "supports_tool_calling=false"
    min_ctx = requirements.get("min_context_window")
    if min_ctx and int(caps.get("context_window") or 0) < int(min_ctx):
        return False, f"context_window<{min_ctx}"
    return True, None


async def build_run_snapshot(
    db: AsyncSession,
    *,
    run_type: str,
    input_snapshot: dict[str, Any] | None = None,
    task_roles: tuple[str, ...] = ("primary_analysis", "report_generation", "review_quality"),
    server_budget_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造 Run 多角色快照（Agent key/version、model_role、Profile 版本、模板、prompt hash、assembler 版本、预算）。"""
    import hashlib

    from reqradar.cognitive_rt.artifacts import template_registry
    from reqradar.cognitive_rt.harness.budgets import resolve_budget
    from reqradar.cognitive_rt.harness.tools import MissingRequiredToolsError, manifest_for_tools, resolve_effective_tools
    from reqradar.cognitive_rt.prompts.assembler import ASSEMBLER_VERSION, build_system_prefix

    template = template_registry.resolve_template_for_run(run_type, input_snapshot)
    agents: dict[str, Any] = {}
    effective_tools: list[str] = []
    primary_run_params: dict[str, Any] = {}
    for task_role in task_roles:
        resolved = await resolve_role_config(db, task_role)
        if resolved is None:
            continue
        agent = dict(resolved["agent"])
        tools = []
        try:
            tools = resolve_effective_tools(
                task_role=task_role, run_type=run_type,
                agent_tools=agent.get("tools") or [], strict_primary=(task_role == "primary_analysis"),
            )
        except MissingRequiredToolsError:
            raise
        except Exception:  # noqa: BLE001
            tools = []
        try:
            system = build_system_prefix(
                task_role=task_role, agent_config=agent, effective_tools=tools,
                tool_manifest=manifest_for_tools(tools), template=template,
                assembler_version=ASSEMBLER_VERSION,
            )
            prompt_hash = hashlib.sha256(system.encode("utf-8")).hexdigest()
        except Exception:  # noqa: BLE001
            prompt_hash = None
        if task_role == "primary_analysis":
            effective_tools = list(tools)
            primary_run_params = dict(agent.get("run_params") or {})
        agents[task_role] = {
            "task_role": task_role,
            "agent_key": resolved.get("agent_key"),
            "agent_version": resolved.get("agent_version"),
            "model_role": resolved.get("model_role"),
            "model_role_fallback_from": resolved.get("model_role_fallback_from"),
            "profile_id": resolved.get("profile_id"),
            "profile_version": resolved.get("profile_version"),
            "system_prompt": agent.get("system_prompt"),
            "system_prompt_hash": prompt_hash,
            "tools": agent.get("tools") or [],
            "effective_tools": tools,
            "run_params": dict(agent.get("run_params") or {}),
        }
    return {
        "schema_version": "v1",
        "run_type": run_type,
        "assembler_version": ASSEMBLER_VERSION,
        "template": template,
        "template_key": template["template_key"],
        "template_version": template["template_version"],
        "agents": agents,
        "effective_tools": effective_tools,
        "budget": resolve_budget(run_type, run_params=primary_run_params, server_override=server_budget_override),
    }
