"""ConversationContextBuilder — 最近消息、产物摘要、Run 状态、有效 SessionInput 摘要。

不依赖 Harness ContextPipeline，不注入 Wiki 正文。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.domain import conversation as conv_service
from reqradar.cognitive_rt.domain.models import Artifact, Run
from reqradar.kernel.models import CognitiveSession


class ConversationContextBuilder:
    async def build(self, db: AsyncSession, session_row: CognitiveSession, *, recent_limit: int = 10) -> dict[str, Any]:
        recent = await conv_service.list_messages(db, session_row.session_id, limit=recent_limit)
        inputs = await conv_service.list_session_inputs(db, session_row.session_id)
        artifacts = (
            await db.execute(select(Artifact).where(Artifact.session_id == session_row.session_id))
        ).scalars().all()
        runs = (
            await db.execute(
                select(Run).where(Run.session_id == session_row.session_id).order_by(Run.created_at.desc()).limit(10)
            )
        ).scalars().all()
        shared = dict((session_row.config or {}).get("input_snapshot") or {})
        return {
            "session_id": str(session_row.session_id),
            "session_status": session_row.status,
            "recent_messages": [
                {
                    "role": m["role"],
                    "message_type": m["message_type"],
                    "content": m["content"][:500],
                    "sequence": m["sequence"],
                }
                for m in recent
            ],
            "artifacts": [
                {"id": str(a.id), "artifact_type": a.artifact_type, "status": a.status}
                for a in artifacts
            ],
            "runs": [
                {"id": str(r.id), "run_type": r.run_type, "status": r.status}
                for r in runs
            ],
            "session_inputs": [
                {"id": i["id"], "input_type": i["input_type"], "content": i["content"][:500]}
                for i in inputs
            ],
            "input_summary": {
                "analysis_focus": shared.get("analysis_focus", ""),
                "depth": shared.get("depth", "standard"),
                "requirement_excerpt": str(shared.get("requirement_text") or "")[:500],
            },
            "wiki_hint": "Session/Project Wiki 可通过检索工具按需查询（不默认注入正文）。",
        }
