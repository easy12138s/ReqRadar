from __future__ import annotations

from reqradar.cognitive_rt.cognition.tools.base import BaseTool, ToolResult
from reqradar.cognitive_rt.cognition.tools.knowledge_lookup import list_knowledge_nodes


class GetProjectProfileTool(BaseTool):
    name = "get_project_profile"
    description = "获取项目画像信息，包括项目描述、技术栈和架构风格"
    required_permissions = ["read:memory"]
    parameters_schema = {
        "name": "get_project_profile",
        "description": "获取项目画像信息，包括项目描述、技术栈和架构风格",
        "parameters": {
            "type": "object",
            "properties": {},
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
        if self.knowledge_client is not None and self.project_id:
            try:
                nodes = await list_knowledge_nodes(
                    self.knowledge_client,
                    project_id=self.project_id,
                    node_types=["ProjectProfile"],
                    limit=5,
                    session_id=self.session_id or None,
                    user_id=self.user_id or None,
                )
            except Exception as exc:  # noqa: BLE001
                return ToolResult(
                    success=False, data="", error=f"knowledge-service 查询失败: {exc}"
                )
            if nodes:
                node = nodes[0]
                props = node.get("properties") if isinstance(node.get("properties"), dict) else {}
                lines = [
                    f"项目名称: {props.get('name') or node.get('title') or '未知'}",
                ]
                description = props.get("description") or node.get("content") or ""
                if description:
                    lines.append(f"描述: {description}")
                architecture = props.get("architecture") or ""
                if architecture:
                    lines.append(f"架构风格: {architecture}")
                tech_stack = props.get("tech_stack")
                if isinstance(tech_stack, dict):
                    for key, value in tech_stack.items():
                        if isinstance(value, list):
                            lines.append(f"{key}: {', '.join(str(v) for v in value)}")
                        elif value:
                            lines.append(f"{key}: {value}")
                elif isinstance(tech_stack, list) and tech_stack:
                    lines.append(f"技术栈: {', '.join(str(v) for v in tech_stack)}")
                return ToolResult(success=True, data="\n".join(lines))
            if self.memory_data:
                return self._format_legacy()
            return ToolResult(
                success=True,
                data="项目知识画像尚未建立，可通过知识库“AI 重建”提交画像候选并审批",
            )

        if not self.memory_data:
            return ToolResult(success=False, data="", error="No memory data")
        return self._format_legacy()

    def _format_legacy(self) -> ToolResult:
        profile = (self.memory_data or {}).get("project_profile", {})
        if not profile or not profile.get("description"):
            overview = (self.memory_data or {}).get("overview", "")
            if not overview:
                return ToolResult(success=True, data="项目画像尚未建立，请先运行 reqradar index")
            profile = self.memory_data or {}

        lines = []
        name = profile.get("name", "")
        overview = profile.get("description", "") or profile.get("overview", "")
        architecture = profile.get("architecture_style", "")

        if name:
            lines.append(f"项目名称: {name}")
        else:
            lines.append("项目名称: 未知")
        if overview:
            lines.append(f"描述: {overview}")
        if architecture:
            lines.append(f"架构风格: {architecture}")

        tech_stack = profile.get("tech_stack", {})
        if isinstance(tech_stack, dict) and tech_stack:
            langs = tech_stack.get("languages", [])
            frameworks = tech_stack.get("frameworks", [])
            deps = tech_stack.get("key_dependencies", [])
            if langs:
                lines.append(f"编程语言: {', '.join(langs)}")
            if frameworks:
                lines.append(f"框架: {', '.join(frameworks)}")
            if deps:
                lines.append(f"关键依赖: {', '.join(deps)}")

        return ToolResult(success=True, data="\n".join(lines))
