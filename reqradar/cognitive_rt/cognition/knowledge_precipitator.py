"""已下线旧 KnowledgePrecipitator 的轻量兼容层（v1.3）。

复杂候选提取已移除；新路径为 Finalization 阶段 `finalization.candidates` 轻量检测器
与 Knowledge Nomination。本模块仅保留 outbox 投递基础设施与新检测器的最小适配。
"""

from __future__ import annotations

import hashlib
from typing import Any

from reqradar.infrastructure.knowledge import KnowledgeServiceClient
from reqradar.infrastructure.knowledge_outbox import enqueue_outbox


def _evidence_entry(evidence: dict[str, Any], *, project_id: str, session_id: str, user_id: str | None = None) -> dict[str, Any]:
    return {
        "item_type": "node",
        "action": "create",
        "entity_type": str(evidence.get("entity_type") or "Risk"),
        "payload": {
            "title": str(evidence.get("title") or evidence.get("content") or "分析候选")[:120],
            "content": str(evidence.get("content") or ""),
            "properties": dict(evidence.get("properties") or {}),
            "tags": list(evidence.get("tags") or []),
            "source": {
                "origin": "analysis",
                "project_id": project_id,
                "session_id": session_id,
                "evidence_id": str(evidence.get("id") or ""),
                "requested_by": user_id,
            },
        },
    }


def build_candidate_outbox_entries(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return list(candidates)


async def enqueue_candidate_outbox(
    session, candidates: list[dict[str, Any]], *, project_id: str, session_id: str | None = None
):
    import uuid

    operation_id = "analysis-candidates:" + hashlib.sha256(
        f"{project_id}:{session_id}:{len(candidates)}".encode()
    ).hexdigest()[:24]
    return await enqueue_outbox(
        session,
        project_id=project_id,
        operation_id=operation_id,
        payload={"items": list(candidates), "source": "analysis"},
        session_id=session_id,
        max_retries=3,
    )


class KnowledgePrecipitator:
    """轻量兼容实现：只生成候选并投递 outbox；不做复杂分类提取。"""

    def __init__(self, *, client: KnowledgeServiceClient | Any | None = None, session_factory: Any = None, deliver_now: bool = True, **_kwargs: Any) -> None:
        self.client = client
        self.session_factory = session_factory
        self.deliver_now = deliver_now

    def extract_candidates(self, agent_data: dict[str, Any], *, project_id: str, session_id: str, user_id: str | None = None) -> list[dict[str, Any]]:
        candidates: list[dict[str, Any]] = []
        report = agent_data.get("final_report_data") or agent_data.get("report_data") or {}
        if isinstance(report, dict):
            for risk in report.get("risks") or []:
                if isinstance(risk, dict):
                    item = _evidence_entry(
                        {"id": risk.get("evidence_id") or "", "entity_type": "Risk", "title": risk.get("description"), "content": risk.get("description") or "", "properties": {"severity": risk.get("severity") or "medium"}},
                        project_id=project_id, session_id=session_id, user_id=user_id,
                    )
                    candidates.append(item)
            for constraint in report.get("constraints") or []:
                text = constraint.get("description") if isinstance(constraint, dict) else str(constraint)
                if text:
                    candidates.append(
                        _evidence_entry(
                            {"entity_type": "Constraint", "title": text, "content": text, "properties": {"constraint_type": "business_rule", "description": text}},
                            project_id=project_id, session_id=session_id, user_id=user_id,
                        )
                    )
        for ev in agent_data.get("evidence_list") or []:
            if isinstance(ev, dict) and str(ev.get("type") or "") in ("term", "glossary"):
                candidates.append(
                    _evidence_entry(
                        {"id": ev.get("id"), "entity_type": "Glossary", "title": str(ev.get("content") or "")[:60], "content": str(ev.get("content") or ""), "properties": {"term": str(ev.get("content") or "").split(":")[0][:40], "definition": str(ev.get("content") or "")}},
                        project_id=project_id, session_id=session_id, user_id=user_id,
                    )
                )
        return candidates

    async def precipitate(self, project_id: str, session_id: str, agent_data: dict[str, Any], user_id: str | None = None) -> bool:
        candidates = self.extract_candidates(agent_data, project_id=project_id, session_id=session_id, user_id=user_id)
        if not candidates or self.session_factory is None:
            return False
        async with self.session_factory() as session:
            row = await enqueue_candidate_outbox(session, candidates, project_id=project_id, session_id=session_id)
            await session.commit()
            operation_id = row.operation_id
        if self.deliver_now and self.client is not None:
            from reqradar.infrastructure.knowledge import build_service_principal
            from reqradar.infrastructure.knowledge_outbox import process_outbox_batch

            principal = build_service_principal(actor_id=f"system:analysis:{session_id}", project_id=project_id, caller_service="cognitive-rt")
            await process_outbox_batch(self.session_factory, self.client, principal_factory=lambda _row: principal)
        return True

    async def close(self) -> None:
        return None
