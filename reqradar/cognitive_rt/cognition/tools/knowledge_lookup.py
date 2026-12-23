"""Agent 工具访问 knowledge-service 的轻量查询适配。"""

from __future__ import annotations

from typing import Any

from reqradar.infrastructure.knowledge import (
    KnowledgeServiceClient,
    build_service_principal,
)


def tool_principal(
    *,
    project_id: str,
    session_id: str | None = None,
    user_id: str | None = None,
) -> Any:
    actor_id = f"system:analysis:{session_id}" if session_id else "system:analysis"
    return build_service_principal(
        actor_id=actor_id,
        project_id=project_id or None,
        role="service",
        caller_service="cognitive-rt",
        request_id=session_id or None,
    )


async def list_knowledge_nodes(
    client: KnowledgeServiceClient,
    *,
    project_id: str,
    node_types: list[str] | tuple[str, ...],
    limit: int = 20,
    session_id: str | None = None,
    user_id: str | None = None,
) -> list[dict[str, Any]]:
    principal = tool_principal(project_id=project_id, session_id=session_id, user_id=user_id)
    nodes: list[dict[str, Any]] = []
    for node_type in node_types:
        data = await client.list_nodes(
            principal,
            params={
                "project_id": project_id,
                "node_type": node_type,
                "status": "approved",
                "limit": limit,
            },
        )
        nodes.extend(item for item in (data.get("items") or []) if isinstance(item, dict))
    return nodes


async def search_knowledge_nodes(
    client: KnowledgeServiceClient,
    *,
    project_id: str,
    node_types: list[str] | tuple[str, ...],
    query: str,
    top_k: int = 5,
    session_id: str | None = None,
    user_id: str | None = None,
) -> list[dict[str, Any]]:
    principal = tool_principal(project_id=project_id, session_id=session_id, user_id=user_id)
    data = await client.search(
        principal,
        project_id,
        query,
        node_types=list(node_types),
        freshness="active",
        top_k=top_k,
    )
    return [item for item in (data.get("fused") or []) if isinstance(item, dict)]
