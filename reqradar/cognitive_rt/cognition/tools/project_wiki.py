"""Project Wiki 检索工具（knowledge-service 非向量过滤检索）。"""

from __future__ import annotations

import json
from typing import Any

from reqradar.cognitive_rt.cognition.tools.base import BaseTool, ToolResult
from reqradar.cognitive_rt.cognition.tools.knowledge_lookup import tool_principal


class SearchProjectWikiTool(BaseTool):
    name = "search_project_wiki"
    description = "按 section/key/关键字/memory_type/status/confidence 过滤检索项目级 Project Wiki（不向量化、不返回全量文档）。"
    required_permissions = ["read:memory"]
    parameters_schema = {
        "name": "search_project_wiki",
        "description": description,
        "parameters": {
            "type": "object",
            "properties": {
                "section": {"type": "string"},
                "key": {"type": "string"},
                "keyword": {"type": "string"},
                "memory_type": {"type": "string", "enum": ["FACT", "DECISION", "FINDING", "ASSUMPTION", "EXPERIENCE"]},
                "status": {"type": "string", "enum": ["ACTIVE", "SUPERSEDED", "CONFLICTED", "ARCHIVED"]},
                "include_history": {"type": "boolean"},
                "min_confidence": {"type": "number"},
                "limit": {"type": "integer"},
            },
        },
    }

    def __init__(
        self,
        *,
        session_id: str,
        project_id: str,
        user_id: str | None = None,
        knowledge_client: Any | None = None,
    ) -> None:
        self.session_id = session_id
        self.project_id = project_id
        self.user_id = user_id
        self.knowledge_client = knowledge_client

    async def execute(self, **kwargs) -> ToolResult:
        if self.knowledge_client is None:
            return ToolResult(success=False, data="", error="knowledge-service client not configured")
        principal = tool_principal(
            project_id=self.project_id, session_id=self.session_id, user_id=self.user_id
        )
        payload = {
            "project_id": self.project_id,
            "section": kwargs.get("section"),
            "key": kwargs.get("key"),
            "keyword": kwargs.get("keyword"),
            "memory_type": kwargs.get("memory_type"),
            "status": kwargs.get("status"),
            "include_history": bool(kwargs.get("include_history") or False),
            "min_confidence": kwargs.get("min_confidence"),
            "limit": int(kwargs.get("limit") or 20),
        }
        try:
            data = await self.knowledge_client.project_wiki_search(principal, **payload)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(success=False, data="", error=str(exc))
        items = list(data.get("items") or [])
        for item in items:
            if item.get("status") == "CONFLICTED":
                item["note"] = "存在显式冲突，不可作为确定事实"
            if item.get("memory_type") == "ASSUMPTION":
                item["unverified"] = True
        return ToolResult(
            success=True,
            data=json.dumps({"items": items, "total": len(items)}, ensure_ascii=False),
            structured_data={"items": items, "total": len(items)},
        )
