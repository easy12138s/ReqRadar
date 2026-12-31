"""MCP 对外工具目录映射说明。

`services/integration/mcp_registry.TOOL_SPECS` 仅作为对外 MCP 目录与目录元数据，
不参与 Agent 工具白名单校验；Agent 白名单唯一事实来源为内部 ToolRegistry 导出的
`reqradar/llm/tool_manifest.json`。本模块提供内外名称的显式映射表。
"""

from __future__ import annotations

# MCP 对外工具名 -> 内部 ToolRegistry 工具名（无直接对应时为 None，仅目录映射）
MCP_TO_INTERNAL_TOOL_MAP: dict[str, str | None] = {
    "get_project_info": "get_project_profile",
    "get_project_cognition": None,
    "search_knowledge": "search_requirements",
    "read_file": "read_file",
    "search_code": "search_code",
    "list_modules": "list_modules",
    "get_dependencies": "get_dependencies",
    "get_contributors": "get_contributors",
    "read_module_summary": "read_module_summary",
    "get_terminology": "get_terminology",
    "search_git_history": "search_git_history",
}


def internal_tool_for_mcp(mcp_tool_name: str) -> str | None:
    return MCP_TO_INTERNAL_TOOL_MAP.get(mcp_tool_name)
