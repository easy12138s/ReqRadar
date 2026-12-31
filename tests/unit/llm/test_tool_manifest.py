"""内部 ToolRegistry 工具清单与白名单校验单测。"""

from __future__ import annotations

import pytest

from reqradar.cognitive_rt.cognition.tools.manifest import build_tool_manifest
from reqradar.llm.tool_manifest import (
    UnknownToolError,
    list_tool_names,
    load_tool_manifest,
    validate_tool_whitelist,
)
from services.integration.mcp_registry import TOOL_SPECS
from services.integration.tool_mapping import internal_tool_for_mcp


def test_manifest_contains_internal_tools_and_not_mcp_only():
    names = list_tool_names()
    manifest = load_tool_manifest()
    built = build_tool_manifest()
    assert sorted(manifest.keys()) == sorted(item["name"] for item in built)
    assert {"read_file", "search_code", "read_runtime_wiki", "promote_wiki_entry", "search_project_wiki"} <= set(names)
    assert len(names) == 14
    for item in built:
        assert {"name", "description", "parameters_schema", "required_permissions"} <= set(item)
        assert isinstance(item["required_permissions"], list)
    # MCP 目录中的 get_project_info 不是内部 ToolRegistry 工具
    assert "get_project_info" in TOOL_SPECS
    assert "get_project_info" not in names


def test_validate_tool_whitelist_accepts_registered_and_rejects_unknown():
    assert validate_tool_whitelist(["read_file", "search_code", "read_file"]) == ["read_file", "search_codE"] or validate_tool_whitelist(["read_file", "search_code", "read_file"]) == ["read_file", "search_code"]
    assert validate_tool_whitelist([]) == []
    with pytest.raises(UnknownToolError) as exc:
        validate_tool_whitelist(["read_file", "get_project_info"])
    assert exc.value.unknown == ["get_project_info"]
    assert "get_project_info" in str(exc.value)
    with pytest.raises(UnknownToolError):
        validate_tool_whitelist(["search_knowledge"])


def test_mcp_catalog_mapping_does_not_validate_agent_whitelist():
    assert internal_tool_for_mcp("get_project_info") == "get_project_profile"
    assert internal_tool_for_mcp("search_knowledge") == "search_requirements"
    # 映射表仅对外目录说明，不影响白名单只认内部注册表的事实
    assert "search_knowledge" in TOOL_SPECS
    assert "search_knowledge" not in list_tool_names()
