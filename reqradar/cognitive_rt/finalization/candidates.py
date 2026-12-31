"""轻量 Knowledge Candidate Detector：只生成候选，不直接写正式知识。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.domain.models import RunResult
from reqradar.kernel.models import CognitiveSession


async def detect_candidates_from_session(
    db: AsyncSession, session_row: CognitiveSession
) -> list[dict[str, Any]]:
    from reqradar.cognitive_rt.domain.models import Run

    runs = (
        await db.execute(select(Run).where(Run.session_id == session_row.session_id))
    ).scalars().all()
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for run in runs:
        rr = (
            await db.execute(select(RunResult).where(RunResult.run_id == run.id))
        ).scalar_one_or_none()
        if rr is None:
            continue
        content = dict(rr.content or {})
        items: list[str] = []
        for key in ("conclusions",):
            for item in content.get(key) or []:
                if isinstance(item, dict):
                    text = str(item.get("statement") or item.get("summary") or "").strip()
                else:
                    text = str(item or "").strip()
                if text:
                    items.append(text)
        for text in items:
            if len(text) < 8 or text in seen:
                continue
            seen.add(text)
            candidates.append(
                {
                    "title": text[:60],
                    "content": text,
                    "knowledge_type": "constraint",
                    "source_type": "FINALIZATION",
                    "source_refs": [
                        {"run_id": str(run.id), "run_result_id": str(rr.id), "content_hash": rr.content_hash}
                    ],
                }
            )
    return candidates


async def finalization_candidate_detector(
    *, db: AsyncSession, session_row: CognitiveSession, nomination_creator=None
) -> dict[str, Any]:
    candidates = await detect_candidates_from_session(db, session_row)
    created = []
    if nomination_creator is not None:
        for cand in candidates:
            res = await nomination_creator(session_id=str(session_row.session_id), **cand)
            created.append(res)
    return {
        "candidates": len(candidates),
        "created_nominations": len(created),
        "items": candidates,
        "formal_knowledge_written": False,
    }
