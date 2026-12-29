"""审批批次展示辅助：把用户 UUID 解析为可读用户名。"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def attach_actor_names(session: AsyncSession | None, payload: dict[str, Any]) -> dict[str, Any]:
    """把审批批次中的用户 UUID 补充为可读用户名（保留原始 actor_id）。"""
    if session is None:
        return payload
    batches = payload.get("batches")
    targets = batches if isinstance(batches, list) else [payload]
    raw_ids: set[uuid.UUID] = set()
    for batch in targets:
        if not isinstance(batch, dict):
            continue
        for key in ("submitted_by", "reviewed_by"):
            try:
                raw_ids.add(uuid.UUID(str(batch.get(key) or "")))
            except (ValueError, TypeError, AttributeError):
                continue
    if not raw_ids:
        return payload
    from reqradar.kernel.models import User

    rows = (
        await session.execute(select(User.id, User.username).where(User.id.in_(raw_ids)))
    ).all()
    names = {str(row.id): row.username for row in rows}
    for batch in targets:
        if not isinstance(batch, dict):
            continue
        for key in ("submitted_by", "reviewed_by"):
            resolved = names.get(str(batch.get(key) or ""))
            if resolved:
                batch[f"{key}_name"] = resolved
    return payload
