"""内部 ToolRegistry 工具元数据导出（Agent 工具白名单唯一事实来源）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def build_tool_manifest() -> list[dict[str, Any]]:
    """从内部工具类导出名称/描述/参数 schema/所需权限。"""
    from reqradar.cognitive_rt.cognition.tools import (
        GetContributorsTool,
        GetDependenciesTool,
        GetProjectProfileTool,
        GetTerminologyTool,
        ListModulesTool,
        PromoteWikiEntryTool,
        ReadFileTool,
        ReadModuleSummaryTool,
        ReadRuntimeWikiTool,
        SearchCodeTool,
        SearchGitHistoryTool,
        SearchRequirementsTool,
        WriteRuntimeWikiTool,
    )
    from reqradar.cognitive_rt.cognition.tools.project_wiki import SearchProjectWikiTool

    tool_classes = [
        ReadFileTool,
        SearchCodeTool,
        ReadModuleSummaryTool,
        ListModulesTool,
        SearchRequirementsTool,
        GetDependenciesTool,
        GetContributorsTool,
        GetProjectProfileTool,
        GetTerminologyTool,
        SearchGitHistoryTool,
        ReadRuntimeWikiTool,
        WriteRuntimeWikiTool,
        PromoteWikiEntryTool,
        SearchProjectWikiTool,
    ]
    manifest: list[dict[str, Any]] = []
    for cls in tool_classes:
        schema = cls.openai_schema()
        function = schema.get("function", {})
        manifest.append(
            {
                "name": function.get("name", cls.name),
                "description": function.get("description", cls.description),
                "parameters_schema": function.get("parameters", {"type": "object", "properties": {}}),
                "required_permissions": list(cls.required_permissions or []),
            }
        )
    manifest.sort(key=lambda item: item["name"])
    return manifest


def export_tool_manifest(path: str | Path | None = None) -> Path:
    target = Path(path) if path else Path(__file__).resolve().parents[4] / "reqradar" / "llm" / "tool_manifest.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps({"version": 1, "tools": build_tool_manifest()}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


if __name__ == "__main__":
    print(export_tool_manifest())
