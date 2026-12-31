"""Run 取消令牌（协作式检查 + DB 状态即时可见）。"""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.domain.models import Run
from reqradar.cognitive_rt.domain.enums import RunStatus


class RunCancelled(Exception):
    code = "RUN_CANCELLED"


class CancellationToken:
    def __init__(self) -> None:
        self._event = asyncio.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    async def check(self) -> None:
        if self._event.is_set():
            raise RunCancelled()

    async def check_db(self, db: AsyncSession, run_id: Any) -> None:
        if self._event.is_set():
            raise RunCancelled()
        row = await db.get(Run, run_id)
        if row is not None and row.status == RunStatus.CANCELLED.value:
            self.cancel()
            raise RunCancelled()
