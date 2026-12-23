from __future__ import annotations

from reqradar.cognitive_rt.cognition.tools.base import BaseTool, ToolResult
from reqradar.cognitive_rt.cognition.tools.knowledge_lookup import search_knowledge_nodes


class SearchRequirementsTool(BaseTool):
    name = "search_requirements"
    description = "在历史需求文档与相关方案知识中进行语义搜索，查找与指定查询相似的需求"
    required_permissions = ["read:history"]
    parameters_schema = {
        "name": "search_requirements",
        "description": "在历史需求文档与相关方案知识中进行语义搜索，查找与指定查询相似的需求",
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
                    node_types=["Requirement", "Solution", "DesignIntent", "Constraint"],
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
                return ToolResult(success=True, data="未找到相似需求或相关知识")
            lines = []
            for item in items:
                node_type = item.get("node_type") or "Knowledge"
                title = item.get("title") or item.get("node_id") or "unknown"
                content = str(item.get("content") or "")[:200].replace("\n", " ")
                score = item.get("rank_score")
                if not isinstance(score, (int, float)):
                    score = item.get("score")
                score_text = (
                    f" (相关度: {round(float(score) * 100, 1)}%)"
                    if isinstance(score, (int, float))
                    else ""
                )
                lines.append(f"- [{node_type}] {title}{score_text}\n  {content}...")
            return ToolResult(success=True, data="\n\n".join(lines))

        if not self.vector_store:
            return ToolResult(success=False, data="", error="Vector store not available")

        try:
            results = self.vector_store.search(query, top_k=top_k)
            if not results:
                return ToolResult(success=True, data="未找到相似需求")

            lines = []
            for r in results:
                title = r.metadata.get("title", r.id)
                similarity = round((1 - r.distance) * 100, 1)
                content_preview = r.content[:150].replace("\n", " ")
                lines.append(f"- [{r.id}] {title} (相似度: {similarity}%)\n  {content_preview}...")

            return ToolResult(success=True, data="\n\n".join(lines))
        except Exception as e:
            return ToolResult(success=False, data="", error=str(e))
