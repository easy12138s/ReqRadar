"""P5 闭环集成测试：分析候选 → Outbox → knowledge-service 待审 → 审批 → 另一 MCP 身份检索。"""

from __future__ import annotations

import os
import uuid

import httpx
import pytest

DEFAULT_ADMIN_DSN = "postgresql+psycopg_async://reqradar:reqradar_dev@127.0.0.1:5433/reqradar_test"
ADMIN_DSN = os.environ.get("TEST_ADMIN_DATABASE_URL", DEFAULT_ADMIN_DSN)


@pytest.mark.asyncio
async def test_analysis_candidate_outbox_approval_and_cross_agent_retrieval(
    app, session_factory, fake_embedding
):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from reqradar.cognitive_rt.cognition.knowledge_precipitator import (
        KnowledgePrecipitator,
    )
    from reqradar.infrastructure.knowledge import (
        KnowledgeServiceClient,
        build_user_principal,
    )
    from reqradar.kernel.models import KnowledgeOutbox, Project

    if "reqradar_test" not in ADMIN_DSN:
        pytest.skip("测试库名必须以 _test 结尾")
    admin_engine = create_async_engine(ADMIN_DSN, pool_pre_ping=True)
    admin_factory = async_sessionmaker(admin_engine, expire_on_commit=False)
    project_id = uuid.uuid4()
    session_id = str(uuid.uuid4())
    try:
        async with admin_factory() as session:
            session.add(
                Project(
                    id=project_id,
                    name=f"closed-loop-{uuid.uuid4().hex[:8]}",
                    source_type="empty",
                    status="ready",
                )
            )
            await session.commit()
    except Exception as exc:  # noqa: BLE001
        await admin_engine.dispose()
        pytest.skip(f"public 测试库表不可用: {exc}")

    cognitive = KnowledgeServiceClient(
        service_id="cognitive-rt",
        base_url="http://knowledge",
        credential="cognitive-secret",
        transport=httpx.ASGITransport(app=app),
    )
    api_client = KnowledgeServiceClient(
        service_id="api-service",
        base_url="http://knowledge",
        credential="api-secret",
        transport=httpx.ASGITransport(app=app),
    )
    mcp_client = KnowledgeServiceClient(
        service_id="integration-service",
        base_url="http://knowledge",
        credential="integration-secret",
        transport=httpx.ASGITransport(app=app),
    )
    try:
        precipitator = KnowledgePrecipitator(
            session_factory=admin_factory,
            client=cognitive,
            deliver_now=True,
        )
        ok = await precipitator.precipitate(
            str(project_id),
            session_id,
            {
                "evidence_list": [
                    {
                        "id": "ev-loop-1",
                        "type": "term",
                        "content": "闭环令牌: 跨会话检索验证术语",
                        "confidence": "high",
                        "source": "llm_extract:闭环令牌",
                    }
                ],
                "dimension_status": {},
                "final_report_data": {
                    "risks": [
                        {
                            "description": "闭环验证风险：候选需审批后才可被 MCP 检索",
                            "severity": "high",
                        }
                    ]
                },
            },
        )
        assert ok is True

        async with admin_factory() as session:
            from sqlalchemy import select

            rows = (
                (
                    await session.execute(
                        select(KnowledgeOutbox).where(KnowledgeOutbox.project_id == project_id)
                    )
                )
                .scalars()
                .all()
            )
            assert rows
            assert all(row.status == "delivered" for row in rows)

        # 审批通过全部批次（pm 身份）
        pm = build_user_principal(
            actor_id="pm-loop",
            project_id=project_id,
            role="pm",
        )
        pending = await api_client.list_pending(pm, params={"project_id": str(project_id)})
        assert pending["total"] >= 1
        for batch in pending["batches"]:
            approved = await api_client.approve(pm, batch["batch_id"], review_comment="loop ok")
            assert approved["status"] == "approved"

        # 另一 MCP 身份（integration-service / dev role）检索到审批后的知识
        agent_b = build_user_principal(
            actor_id="mcp-agent-b",
            project_id=project_id,
            role="dev",
            key_id="key-agent-b",
        )
        result = await mcp_client.search(
            agent_b,
            str(project_id),
            "闭环令牌",
            top_k=5,
            freshness="active",
            confidence_min=0.6,
        )
        titles = {item["title"] for item in result["fused"]}
        assert "闭环令牌" in titles

        # 待审候选未审批前不可被检索（再提交一个并验证 pending 不可见）
        op_id = f"analysis:pending:{uuid.uuid4()}"
        submit = await cognitive.submit(
            build_user_principal(actor_id="system:analysis", project_id=project_id, role="service"),
            project_id=str(project_id),
            operation_id=op_id,
            items=[
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": "Glossary",
                    "payload": {
                        "title": "未审批闭环术语",
                        "content": "未审批内容",
                        "properties": {
                            "term": "未审批闭环术语",
                            "definition": "未审批内容",
                        },
                        "source": {"origin": "analysis", "evidence_id": "ev-x"},
                    },
                }
            ],
        )
        assert submit["status"] == "pending_review"
        before = await mcp_client.search(agent_b, str(project_id), "未审批闭环术语", top_k=5)
        assert all(item["title"] != "未审批闭环术语" for item in before["fused"])
    finally:
        await cognitive.close()
        await api_client.close()
        await mcp_client.close()
        async with admin_factory() as session:
            from sqlalchemy import delete

            await session.execute(
                delete(KnowledgeOutbox).where(KnowledgeOutbox.project_id == project_id)
            )
            await session.execute(delete(Project).where(Project.id == project_id))
            await session.commit()
        await admin_engine.dispose()
