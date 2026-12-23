from __future__ import annotations

from reqradar.cognitive_rt.cognition.tools.base import BaseTool, ToolResult
from reqradar.cognitive_rt.cognition.tools.knowledge_lookup import list_knowledge_nodes


class ReadModuleSummaryTool(BaseTool):
    name = "read_module_summary"
    description = "获取指定模块的职责描述和代码摘要"
    required_permissions = ["read:memory"]
    parameters_schema = {
        "name": "read_module_summary",
        "description": "获取指定模块的职责描述和代码摘要",
        "parameters": {
            "type": "object",
            "properties": {
                "module_name": {
                    "type": "string",
                    "description": "模块名称（如 agent、modules/memory）",
                },
            },
            "required": ["module_name"],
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
        module_name = str(kwargs.get("module_name", "") or "").strip()
        if not module_name:
            return ToolResult(success=False, data="", error="No module name provided")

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
                if props.get("module_kind") == "code_directory":
                    continue
                name = str(props.get("module_name") or node.get("title") or "")
                if name == module_name or module_name.lower() in name.lower():
                    lines = [f"模块: {name}"]
                    if props.get("responsibility") or node.get("content"):
                        lines.append(f"职责: {props.get('responsibility') or node.get('content')}")
                    paths = props.get("paths")
                    if isinstance(paths, list) and paths:
                        lines.append(f"路径: {', '.join(str(p) for p in paths)}")
                    depends = props.get("depends_on_modules")
                    if isinstance(depends, list) and depends:
                        lines.append(f"依赖模块: {', '.join(str(d) for d in depends)}")
                    for key, label in (
                        ("tech_stack", "技术栈"),
                        ("owner", "负责人"),
                        ("entry_points", "入口"),
                    ):
                        value = props.get(key)
                        if value:
                            if isinstance(value, list):
                                value = ", ".join(str(v) for v in value)
                            lines.append(f"{label}: {value}")
                    return ToolResult(success=True, data="\n".join(lines))
            return ToolResult(success=True, data=f"未找到模块: {module_name}")

        if not self.memory_data:
            return ToolResult(success=False, data="", error="No memory data")

        for m in self.memory_data.get("modules", []):
            if m.get("name") == module_name or module_name.lower() in m.get("name", "").lower():
                lines = [f"模块: {m.get('name', '')}"]
                if m.get("responsibility"):
                    lines.append(f"职责: {m['responsibility']}")
                if m.get("code_summary"):
                    lines.append(f"代码摘要: {m['code_summary']}")
                if m.get("key_classes"):
                    lines.append(f"核心类: {', '.join(m['key_classes'])}")
                return ToolResult(success=True, data="\n".join(lines))

        return ToolResult(success=True, data=f"未找到模块: {module_name}")
