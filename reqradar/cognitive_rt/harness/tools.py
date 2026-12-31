"""生效工具集解析：Agent 白名单 ∩ 平台按任务角色/run_type 允许集。"""

from __future__ import annotations

from typing import Any

from reqradar.llm.tool_manifest import load_tool_manifest

READ_TOOLS = frozenset(
    {
        "read_file",
        "search_code",
        "read_module_summary",
        "list_modules",
        "search_requirements",
        "get_dependencies",
        "get_contributors",
        "get_project_profile",
        "get_terminology",
        "search_git_history",
        "knowledge_lookup",
        "read_runtime_wiki",
        "search_project_wiki",
    }
)
ANALYSIS_TOOLS = frozenset({"find_impact", "trace_dependencies"})
MUTATION_TOOLS = frozenset(
    {
        "write_runtime_wiki",
        "promote_wiki_entry",
        "write_project_wiki",
        "create_nomination",
        "edit_artifact",
    }
)
ALL_TOOLS = READ_TOOLS | ANALYSIS_TOOLS | MUTATION_TOOLS

TOOL_TIERS: dict[str, str] = {
    **{name: "Read" for name in READ_TOOLS},
    **{name: "Analysis" for name in ANALYSIS_TOOLS},
    **{name: "Mutation" for name in MUTATION_TOOLS},
}

# 平台按任务角色允许的工具集
ROLE_ALLOWED_TOOLS: dict[str, frozenset[str]] = {
    "primary_analysis": READ_TOOLS | ANALYSIS_TOOLS | MUTATION_TOOLS,
    "report_generation": frozenset(),
    "review_quality": READ_TOOLS,
    "conversation_intent": frozenset(),
    "conversation_reply": frozenset(),
    "auxiliary_retrieval": READ_TOOLS,
    "auxiliary_summary": frozenset(),
    "auxiliary_wiki": READ_TOOLS | {"write_runtime_wiki"},
}

# Run 类型禁止的 Mutation 工具（LOCAL_VALIDATION 禁止所有 Mutation）
RUN_TYPE_DISALLOWED_TIERS: dict[str, frozenset[str]] = {
    "FULL_ANALYSIS": frozenset(),
    "INCREMENTAL_EXPLORATION": frozenset(),
    "LOCAL_VALIDATION": frozenset({"Mutation"}),
    "PLAN_GENERATION": frozenset(),
}

REQUIRED_PRIMARY_READ_TOOLS = frozenset({"read_file", "search_code"})


class MissingRequiredToolsError(ValueError):
    code = "MISSING_REQUIRED_TOOLS"
    status_code = 409

    def __init__(self, missing: list[str]) -> None:
        self.missing = missing
        super().__init__(f"primary_analysis 缺少必需只读工具: {', '.join(missing)}")


def tool_tier(name: str) -> str:
    return TOOL_TIERS.get(name, "Read")


def platform_allowed_for(task_role: str, run_type: str | None) -> frozenset[str]:
    allowed = ROLE_ALLOWED_TOOLS.get(task_role, frozenset())
    disallowed_tiers = RUN_TYPE_DISALLOWED_TIERS.get(str(run_type or "FULL_ANALYSIS"), frozenset())
    if not disallowed_tiers:
        return allowed
    return frozenset(name for name in allowed if tool_tier(name) not in disallowed_tiers)


def resolve_effective_tools(
    *,
    task_role: str,
    run_type: str | None,
    agent_tools: list[str] | None,
    strict_primary: bool = True,
    respect_tools_mode: bool = True,
    tools_mode: str = "intersect",
) -> list[str]:
    """显式空白名单=无工具（不回退全量）；与平台允许集求交集。"""
    whitelist = list(agent_tools or [])
    if not whitelist:
        effective: list[str] = []
    else:
        platform_allowed = platform_allowed_for(task_role, run_type)
        effective = sorted(set(whitelist) & set(platform_allowed))
    if task_role == "primary_analysis" and strict_primary:
        missing = sorted(REQUIRED_PRIMARY_READ_TOOLS - set(effective))
        if missing:
            raise MissingRequiredToolsError(missing)
    return effective


def manifest_for_tools(tools: list[str]) -> dict[str, dict[str, Any]]:
    manifest = load_tool_manifest()
    return {name: manifest[name] for name in sorted(tools) if name in manifest}


def openai_tool_schemas(tools: list[str]) -> list[dict[str, Any]]:
    manifest = manifest_for_tools(tools)
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": meta.get("description", ""),
                "parameters": meta.get("parameters_schema", {"type": "object", "properties": {}}),
            },
        }
        for name, meta in manifest.items()
    ]


def assert_tool_allowed(name: str, effective_tools: list[str]) -> None:
    if name not in set(effective_tools):
        from reqradar.cognitive_rt.domain.principal import PrincipalError

        raise PrincipalError(f"工具 {name} 不在当前 Run 生效工具集", code="TOOL_NOT_ALLOWED", status_code=403)
