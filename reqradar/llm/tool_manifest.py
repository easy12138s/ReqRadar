"""机器可读内部工具清单加载与 Agent 工具白名单校验。"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any


class UnknownToolError(ValueError):
    """工具白名单包含未在内部 ToolRegistry 注册的工具名。"""

    def __init__(self, unknown: list[str]) -> None:
        self.unknown = list(unknown)
        super().__init__(f"未知工具: {', '.join(self.unknown)}")


@lru_cache(maxsize=1)
def load_tool_manifest() -> dict[str, dict[str, Any]]:
    path = Path(__file__).resolve().parent / "tool_manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    tools = data.get("tools") if isinstance(data, dict) else []
    return {
        str(item["name"]): item
        for item in tools
        if isinstance(item, dict) and item.get("name")
    }


def list_tool_names() -> list[str]:
    return sorted(load_tool_manifest().keys())


def get_tool_metadata(name: str) -> dict[str, Any] | None:
    return load_tool_manifest().get(name)


def validate_tool_whitelist(tools: list[str] | None) -> list[str]:
    """校验工具白名单只引用内部注册表；未知工具拒绝。"""
    if not tools:
        return []
    known = load_tool_manifest()
    normalized = [str(name).strip() for name in tools if str(name).strip()]
    unknown = sorted({name for name in normalized if name not in known})
    if unknown:
        raise UnknownToolError(unknown)
    # 去重并保持顺序
    seen: set[str] = set()
    result: list[str] = []
    for name in normalized:
        if name not in seen:
            seen.add(name)
            result.append(name)
    return result


def reload_manifest() -> None:
    load_tool_manifest.cache_clear()
