"""旧 KnowledgePrecipitator 已收敛为轻量兼容层；验证只产出候选且 outbox 可投递。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from reqradar.cognitive_rt.cognition.knowledge_precipitator import (
    KnowledgePrecipitator,
    enqueue_candidate_outbox,
)
from reqradar.infrastructure.knowledge_outbox import process_outbox_batch
from reqradar.kernel.models import KnowledgeOutbox


class FakeClient:
    service_id = "cognitive-rt"

    def __init__(self):
        self.calls = []

    async def submit(self, principal, **kwargs):
        self.calls.append(kwargs)
        return {"batch_id": "b-1", "status": "pending_review"}


async def test_lightweight_precipitator_candidates_and_outbox(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    p = KnowledgePrecipitator(client=FakeClient(), session_factory=factory, deliver_now=False)
    candidates = p.extract_candidates(
        {"final_report_data": {"risks": [{"description": "风险一", "severity": "high"}]}, "evidence_list": []},
        project_id=project_id, session_id="s1", user_id="u1",
    )
    assert len(candidates) == 1
    assert candidates[0]["entity_type"] == "Risk"
    assert candidates[0]["payload"]["source"]["origin"] == "analysis"
    assert await p.precipitate(project_id, "s1", {"final_report_data": {"risks": [{"description": "风险一"}]}}) is True
    async with factory() as db:
        rows = (await db.execute(select(KnowledgeOutbox))).scalars().all()
        assert len(rows) == 1 and rows[0].status == "pending"
    # 投递基建保留
    called = []

    class Client:
        service_id = "cognitive-rt"

        async def submit(self, principal, **kwargs):
            called.append(kwargs)
            return {"batch_id": "b-2"}

    from reqradar.infrastructure.knowledge import build_service_principal

    principal = build_service_principal(actor_id="system:analysis:s1", project_id=project_id, caller_service="cognitive-rt")
    await process_outbox_batch(factory, Client(), principal_factory=lambda _row: principal)
    async with factory() as db:
        row = (await db.execute(select(KnowledgeOutbox))).scalars().first()
        assert row.status == "delivered"
    assert called
