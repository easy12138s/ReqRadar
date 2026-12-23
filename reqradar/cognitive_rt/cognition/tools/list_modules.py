from __future__ import annotations

from reqradar.cognitive_rt.cognition.tools.base import BaseTool, ToolResult
from reqradar.cognitive_rt.cognition.tools.knowledge_lookup import list_knowledge_nodes


class ListModulesTool(BaseTool):
    name = "list_modules"
    description = "列出项目中的所有模块及其职责"
    required_permissions = ["read:memory"]
    parameters_schema = {
        "name": "list_modules",
        "description": "列出项目中的所有模块及其职责",
        "parameters": {
            "type": "object",
            "properties": {
                "include_code_directories": {
                    "type": "boolean",
                    "description": "是否包含代码目录型 ModuleProfile（默认仅业务模块）",
                },
            },
        },
    }

    def __init__(
        self,
        memory_data: dict | None = None,
        *,
        knowledge_client=None,
        project_id: str = "",
        session_id: str = "",
        user_id: str = "",
    ):
        self.memory_data = memory_data
        self.knowledge_client = knowledge_client
        self.project_id = project_id
        self.session_id = session_id
        self.user_id = user_id

    async def execute(self, **kwargs) -> ToolResult:
        lines: list[str] = []
        include_code_directories = bool(kwargs.get("include_code_directories", False))
        if self.knowledge_client is not None and self.project_id:
            try:
                nodes = await list_knowledge_nodes(
                    self.knowledge_client,
                    project_id=self.project_id,
                    node_types=["ModuleProfile"],
                    limit=100,
                    session_id=self.session_id or None,
                    user_id=self.user_id or None,
                )
            except Exception as exc:  # noqa: BLE001
                return ToolResult(
                    success=False, data="", error=f"knowledge-service 查询失败: {exc}"
                )
            for node in nodes:
                props = node.get("properties") if isinstance(node.get("properties"), dict) else {}
                if not include_code_directories and props.get("module_kind") == "code_directory":
                    continue
                name = str(props.get("module_name") or node.get("title") or "unknown")
                responsibility = str(
                    props.get("responsibility") or node.get("content") or "职责未定义"
                )
                lines.append(f"- {name}: {responsibility}")
            if not lines:
                return ToolResult(success=True, data="项目知识库尚未建立模块画像")
            return ToolResult(success=True, data="\n".join(lines))

        if not self.memory_data:
            return ToolResult(success=False, data="", error="No memory data")

        modules = self.memory_data.get("modules", [])
        if not modules:
            return ToolResult(success=True, data="项目尚未建立模块画像")

        for m in modules:
            line = f"- {m.get('name', 'unknown')}: {m.get('responsibility', '职责未定义')}"
            lines.append(line)

        return ToolResult(success=True, data="\n".join(lines))
