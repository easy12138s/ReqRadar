"""审批并发/幂等安全回归：过期 identity map 不得重复创建知识节点。"""

from __future__ import annotations

import uuid

import pytest


@pytest.mark.asyncio
async def test_stale_identity_approve_does_not_duplicate_node(
    session_factory, fake_embedding, project_id
):
    from sqlalchemy import func, select

    from reqradar.knowledge_svc.application.principal import PrincipalContext
    from reqradar.knowledge_svc.application.submit import submit_knowledge
    from reqradar.knowledge_svc.approval.executor import review_approve
    from reqradar.knowledge_svc.approval.repository import (
        BatchStatusError,
        list_pending_batches,
    )
    from reqradar.knowledge_svc.knowledge.age_store import AGEGraphStore
    from reqradar.knowledge_svc.knowledge.models import KnowledgeNode
    from reqradar.knowledge_svc.search.vector import VectorSearcher

    pm = PrincipalContext(
        actor_id="pm-concurrency",
        role="pm",
        project_scope=frozenset({project_id}),
        caller_service="api-service",
    )
    graph_store = AGEGraphStore("reqradar_knowledge")
    vector_searcher = VectorSearcher(fake_embedding)
    title = f"并发审批术语-{uuid.uuid4().hex[:8]}"

    async with session_factory() as submit_session:
        submitted = await submit_knowledge(
            submit_session,
            principal=pm,
            project_id=project_id,
            operation_id=f"op-concurrency-{uuid.uuid4()}",
            items=[
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": "Glossary",
                    "payload": {
                        "title": title,
                        "content": f"{title}: 并发审批只应写入一次",
                        "properties": {"term": title, "definition": "并发审批只应写入一次"},
                        "tags": ["concurrency"],
                        "source": {"origin": "user"},
                    },
                }
            ],
            graph_store=graph_store,
            embedding_client=fake_embedding,
            vector_searcher=vector_searcher,
        )
    batch_id = uuid.UUID(submitted["batch_id"])

    # 模拟批量审批请求：先把 pending 批次加载进 session（identity map 中为 pending）
    async with session_factory() as stale_session:
        loaded = await list_pending_batches(stale_session, project_id=project_id, with_items=False)
        assert any(b.id == batch_id for b in loaded)

        # 另一个请求先完成审批并提交
        async with session_factory() as winner_session:
            await review_approve(
                winner_session,
                batch_id=batch_id,
                reviewed_by="pm-winner",
                graph_store=graph_store,
                embedding_client=fake_embedding,
                vector_searcher=vector_searcher,
            )
            await winner_session.commit()

        # 过期 session 再次审批：必须刷新到 approved 并抛状态冲突，而不是重复写节点
        with pytest.raises(BatchStatusError):
            await review_approve(
                stale_session,
                batch_id=batch_id,
                reviewed_by="pm-stale",
                graph_store=graph_store,
                embedding_client=fake_embedding,
                vector_searcher=vector_searcher,
            )
        await stale_session.rollback()

    async with session_factory() as check_session:
        count = (
            await check_session.execute(
                select(func.count())
                .select_from(KnowledgeNode)
                .where(
                    KnowledgeNode.project_id == project_id,
                    KnowledgeNode.title == title,
                    KnowledgeNode.is_deleted.is_(False),
                )
            )
        ).scalar_one()
        assert count == 1
