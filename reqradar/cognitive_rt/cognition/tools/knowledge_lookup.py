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


async def record_consumption_for_nodes(
    client: KnowledgeServiceClient,
    *,
    project_id: str,
    node_ids: list[str],
    session_id: str | None = None,
    run_id: str | None = None,
    consumer_type: str = "tool_return",
    user_id: str | None = None,
) -> None:
    """知识消费观测：记录引用计数，不修改知识 confidence；失败不阻塞工具返回。"""
    if not node_ids:
        return
    principal = tool_principal(project_id=project_id, session_id=session_id, user_id=user_id)
    for node_id in node_ids:
        try:
            await client.record_consumption(
                principal,
                knowledge_id=str(node_id),
                project_id=project_id,
                session_id=session_id,
                run_id=run_id,
                consumer_type=consumer_type,
            )
        except Exception:  # noqa: BLE001 - 观测失败不影响工具结果
            continue


async def search_knowledge_nodes(
    client: KnowledgeServiceClient,
    *,
    project_id: str,
    node_types: list[str] | tuple[str, ...],
    query: str,
    top_k: int = 5,
    session_id: str | None = None,
    user_id: str | None = None,
    run_id: str | None = None,
    consumer_type: str = "tool_return",
    record_consumption: bool = True,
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
    items = [item for item in (data.get("fused") or []) if isinstance(item, dict)]
    if record_consumption and hasattr(client, "record_consumption"):
        await record_consumption_for_nodes(
            client,
            project_id=project_id,
            node_ids=[str(item.get("node_id") or item.get("id")) for item in items if item.get("node_id") or item.get("id")],
            session_id=session_id,
            run_id=run_id,
            consumer_type=consumer_type,
            user_id=user_id,
        )
    return items
