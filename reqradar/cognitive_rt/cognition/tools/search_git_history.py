from __future__ import annotations

from reqradar.cognitive_rt.cognition.tools.base import BaseTool, ToolResult
from reqradar.cognitive_rt.cognition.tools.knowledge_lookup import search_knowledge_nodes


class SearchGitHistoryTool(BaseTool):
    name = "search_git_history"
    description = "在历史事故、踩坑记录与决策知识中进行语义搜索"
    required_permissions = ["read:git"]
    parameters_schema = {
        "name": "search_git_history",
        "description": "在历史事故、踩坑记录与决策知识中进行语义搜索",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "语义搜索查询文本",
                },
                "top_k": {
                    "type": "integer",
                    "description": "返回结果数量，默认5",
                },
            },
            "required": ["query"],
        },
    }

    def __init__(
        self,
        vector_store=None,
        *,
        knowledge_client=None,
        project_id: str = "",
        session_id: str = "",
        user_id: str = "",
    ):
        self.vector_store = vector_store
        self.knowledge_client = knowledge_client
        self.project_id = project_id
        self.session_id = session_id
        self.user_id = user_id

    async def execute(self, **kwargs) -> ToolResult:
        query = str(kwargs.get("query", "") or "").strip()
        top_k = int(kwargs.get("top_k", 5) or 5)
        if not query:
            return ToolResult(success=False, data="", error="No query provided")

        if self.knowledge_client is not None and self.project_id:
            try:
                items = await search_knowledge_nodes(
                    self.knowledge_client,
                    project_id=self.project_id,
                    node_types=["Incident", "Pitfall", "Decision"],
                    query=query,
                    top_k=top_k,
                    session_id=self.session_id or None,
                    user_id=self.user_id or None,
                )
            except Exception as exc:  # noqa: BLE001
                return ToolResult(
                    success=False, data="", error=f"knowledge-service 查询失败: {exc}"
                )
            if not items:
                return ToolResult(success=True, data="未找到相关历史事故/决策记录")
            lines = []
            for item in items:
                node_type = item.get("node_type") or "History"
                title = item.get("title") or item.get("node_id") or "unknown"
                content = str(item.get("content") or "")[:200].replace("\n", " ")
                lines.append(f"- [{node_type}] {title}\n  {content}...")
            return ToolResult(success=True, data="\n\n".join(lines))

        if not self.vector_store:
            return ToolResult(success=False, data="", error="Vector store not available")

        try:
            results = self.vector_store.search(query, top_k=top_k)
            if not results:
                return ToolResult(success=True, data="未找到相关提交记录")

            lines = []
            for r in results:
                author = r.metadata.get("author", "unknown")
                date = r.metadata.get("date", "")
                similarity = round((1 - r.distance) * 100, 1)
                content_preview = r.content[:200].replace("\n", " ")
                lines.append(
                    f"- [{r.id}] Author: {author}, Date: {date} (相似度: {similarity}%)\n  {content_preview}..."
                )

            return ToolResult(success=True, data="\n\n".join(lines))
        except Exception as e:
            return ToolResult(success=False, data="", error=str(e))
