from __future__ import annotations

from reqradar.cognitive_rt.cognition.tools.base import BaseTool, ToolResult
from reqradar.cognitive_rt.cognition.tools.knowledge_lookup import list_knowledge_nodes


class GetTerminologyTool(BaseTool):
    name = "get_terminology"
    description = "获取项目已知的术语定义列表"
    required_permissions = ["read:memory"]
    parameters_schema = {
        "name": "get_terminology",
        "description": "获取项目已知的术语定义列表",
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
        terms: list[dict] = []
        if self.knowledge_client is not None and self.project_id:
            try:
                nodes = await list_knowledge_nodes(
                    self.knowledge_client,
                    project_id=self.project_id,
                    node_types=["Glossary"],
                    limit=50,
                    session_id=self.session_id or None,
                    user_id=self.user_id or None,
                )
            except Exception as exc:  # noqa: BLE001
                return ToolResult(
                    success=False, data="", error=f"knowledge-service 查询失败: {exc}"
                )
            for node in nodes:
                props = node.get("properties") if isinstance(node.get("properties"), dict) else {}
                term = str(props.get("term") or node.get("title") or "").strip()
                definition = str(props.get("definition") or node.get("content") or "").strip()
                if term:
                    terms.append(
                        {
                            "term": term,
                            "definition": definition or "未定义",
                            "domain": str(props.get("domain") or ""),
                        }
                    )
        elif self.memory_data:
            terms = list(self.memory_data.get("terminology", []))
        else:
            return ToolResult(success=False, data="", error="No memory data")

        if not terms:
            return ToolResult(success=True, data="项目尚未积累术语定义")

        lines = []
        for t in terms:
            line = f"- {t.get('term', '')}: {t.get('definition', '未定义')}"
            if t.get("domain"):
                line += f" [{t['domain']}]"
            lines.append(line)

        return ToolResult(
            success=True,
            data="\n".join(lines),
            structured_data={
                "terms": [
                    {
                        "term": t.get("term", ""),
                        "definition": t.get("definition", ""),
                        "domain": t.get("domain", ""),
                    }
                    for t in terms
                ]
            },
        )
