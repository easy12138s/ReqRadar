from __future__ import annotations

from reqradar.cognitive_rt.cognition.tools.base import BaseTool, ToolResult
from reqradar.cognitive_rt.cognition.tools.knowledge_lookup import list_knowledge_nodes


class GetDependenciesTool(BaseTool):
    name = "get_dependencies"
    description = "查询指定模块的上下游依赖关系"
    required_permissions = ["read:code"]
    parameters_schema = {
        "name": "get_dependencies",
        "description": "查询指定模块的上下游依赖关系",
        "parameters": {
            "type": "object",
            "properties": {
                "module": {
                    "type": "string",
                    "description": "模块名称（如 agent、modules/memory）",
                },
            },
            "required": ["module"],
        },
    }

    def __init__(
        self,
        code_graph=None,
        memory_data: dict | None = None,
        *,
        knowledge_client=None,
        project_id: str = "",
        session_id: str = "",
        user_id: str = "",
    ):
        self.code_graph = code_graph
        self.memory_data = memory_data
        self.knowledge_client = knowledge_client
        self.project_id = project_id
        self.session_id = session_id
        self.user_id = user_id

    async def execute(self, **kwargs) -> ToolResult:
        module_name = str(kwargs.get("module", "") or "").strip()

        if not module_name:
            return ToolResult(success=False, data="", error="No module name")

        lines = [f"模块 '{module_name}' 的依赖分析:"]
        relevant_paths: list[str] = []  # 收集受影响模块路径，用于结构化回写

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
            matched = False
            for node in nodes:
                props = node.get("properties") if isinstance(node.get("properties"), dict) else {}
                if props.get("module_kind") == "code_directory":
                    continue
                name = str(props.get("module_name") or node.get("title") or "")
                if not name:
                    continue
                if name == module_name or module_name.lower() in name.lower():
                    matched = True
                    lines.append(f"模块: {name}")
                    if props.get("responsibility") or node.get("content"):
                        lines.append(f"职责: {props.get('responsibility') or node.get('content')}")
                    deps = props.get("depends_on_modules")
                    if isinstance(deps, list) and deps:
                        lines.append(f"声明依赖: {', '.join(str(d) for d in deps)}")
                        relevant_paths.extend(str(d) for d in deps)
                    else:
                        lines.append("声明依赖: 无（可能需从代码推断）")
                    paths = props.get("paths")
                    if isinstance(paths, list):
                        relevant_paths.extend(str(p) for p in paths)
            if not matched:
                lines.append(
                    "知识库中未找到匹配的 ModuleProfile（可先通过知识库 AI 重建/审批建立模块画像）"
                )

        if self.memory_data:
            for m in self.memory_data.get("modules", []):
                if m.get("name") == module_name or module_name.lower() in m.get("name", "").lower():
                    deps = m.get("dependencies", [])
                    if deps:
                        lines.append(f"声明依赖: {', '.join(deps)}")
                        relevant_paths.extend(deps)
                    else:
                        lines.append("声明依赖: 无（可能需从代码推断）")

        if self.code_graph:
            import_lines = []
            for f in self.code_graph.files:
                if module_name.lower() in f.path.lower():
                    relevant_paths.append(f.path)  # 匹配到的文件加入影响范围
                    for imp in f.imports:
                        if "reqradar" in imp:
                            import_lines.append(f"  {imp}")
            if import_lines:
                lines.append("代码级依赖（reqradar内部）:")
                lines.extend(import_lines[:10])

        # 去重保持顺序，避免结构化数据中出现重复路径
        seen: set[str] = set()
        unique_paths = [p for p in relevant_paths if not (p in seen or seen.add(p))]

        return ToolResult(
            success=True,
            data="\n".join(lines),
            structured_data={
                "impact_modules": [{"path": p, "relevance": "medium"} for p in unique_paths]
            },
        )
