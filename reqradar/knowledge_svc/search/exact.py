"""代码标识符精确检索：name/file_path 精确匹配，signature 支持函数前缀。"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import case, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.knowledge.models import KnowledgeNode
from reqradar.knowledge_svc.search.filters import FilterSpec, compile_sqlalchemy
from reqradar.knowledge_svc.search.fusion import SearchResult, _truncate


def _signature_prefix(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return escaped + "(%"


class ExactIdentifierSearcher:
    """对 CodeSnippet 的结构化标识符做确定性检索并稳定排序。"""

    async def search(
        self,
        session: AsyncSession,
        exact_terms: Sequence[str],
        top_k: int = 50,
        filters: FilterSpec | None = None,
    ) -> list[SearchResult]:
        if top_k < 0:
            raise ValueError("top_k 必须 >= 0")
        if top_k == 0 or not exact_terms:
            return []

        name = KnowledgeNode.properties["name"].astext
        file_path = KnowledgeNode.properties["file_path"].astext
        signature = KnowledgeNode.properties["signature"].astext
        match_count: Any = None
        for term in exact_terms:
            condition = or_(
                name == term,
                file_path == term,
                signature == term,
                signature.like(_signature_prefix(term), escape="\\"),
            )
            term_score = case((condition, 1), else_=0)
            match_count = term_score if match_count is None else match_count + term_score

        field_priority = case(
            (name.in_(exact_terms), 0),
            (file_path.in_(exact_terms), 1),
            else_=2,
        )
        stmt = (
            select(KnowledgeNode)
            .where(KnowledgeNode.type == "CodeSnippet")
            .where(
                or_(
                    name.in_(exact_terms),
                    file_path.in_(exact_terms),
                    signature.in_(exact_terms),
                    *(signature.like(_signature_prefix(term), escape="\\") for term in exact_terms),
                )
            )
            .order_by(match_count.desc(), field_priority, KnowledgeNode.id)
            .limit(top_k)
        )
        where_clauses = compile_sqlalchemy(filters)
        if where_clauses:
            stmt = stmt.where(*where_clauses)

        result = await session.execute(stmt)
        return [
            SearchResult(
                node_id=node.id,
                title=node.title,
                content=_truncate(node.content),
                node_type=node.type,
                score=None,
                source="exact",
                properties=node.properties or {},
                tags=node.tags or [],
                version=node.version,
                confidence_score=node.confidence_score,
                provenance_type=getattr(node, "provenance_type", None),
                trust_level=getattr(node, "trust_level", None),
                impact_level=getattr(node, "impact_level", None),
                score_kind="exact",
            )
            for node in result.scalars()
        ]
