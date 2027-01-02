"""v1.3 后台执行驱动：消费 PENDING Run、租约过期的 RUNNING Run 与待执行/待重试 Finalization。"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import and_, or_, select

from reqradar.cognitive_rt.domain.run import RunError
from reqradar.cognitive_rt.domain.models import Finalization, Run
from reqradar.cognitive_rt.finalization.service import FinalizationError
from reqradar.cognitive_rt.finalization import service as finalization_service
from reqradar.cognitive_rt.harness.run_executor import RunExecutor

logger = logging.getLogger("reqradar.cognitive_rt.runtime.run_worker")


class RunWorker:
    """进程内 asyncio 后台 worker（DB 原子领取/租约保证多实例下仅一个执行者）。"""

    def __init__(
        self,
        session_factory: Any,
        *,
        llm_call: Any,
        tool_executor: Any = None,
        review_llm_call: Any = None,
        poll_interval: float | None = None,
        process_finalizations: bool = True,
        project_wiki_processor: Any = None,
        candidate_detector: Any = None,
        usage_aggregator: Any = None,
        worker_id: str | None = None,
    ) -> None:
        self._worker_id = worker_id or f"v13-worker-{uuid4().hex[:8]}"
        self._factory = session_factory
        self._llm_call = llm_call
        self._review_llm_call = review_llm_call
        self._tool_executor = tool_executor
        self._poll_interval = float(
            poll_interval
            if poll_interval is not None
            else os.environ.get("ANALYSIS_WORKER_POLL_INTERVAL", "1.0")
        )
        self._process_finalizations = process_finalizations
        self._project_wiki_processor = project_wiki_processor
        self._candidate_detector = candidate_detector
        self._usage_aggregator = usage_aggregator
        self._task: asyncio.Task[Any] | None = None
        self._stopped = False

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stopped = False
        self._task = asyncio.create_task(self._loop(), name="analysis-run-worker")

    async def stop(self) -> None:
        self._stopped = True
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def _loop(self) -> None:
        while not self._stopped:
            did_work = False
            try:
                did_work = await self._process_one_run() or did_work
                if self._process_finalizations:
                    did_work = await self._process_one_finalization() or did_work
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 后台循环不因单次失败退出
                logger.warning("分析后台 worker 本轮执行异常: %s", exc)
                await asyncio.sleep(self._poll_interval)
                continue
            if not did_work:
                await asyncio.sleep(self._poll_interval)

    async def _process_one_run(self) -> bool:
        now = datetime.now(UTC)
        async with self._factory() as db:
            row = (
                await db.execute(
                    select(Run)
                    .where(
                        or_(
                            Run.status == "PENDING",
                            and_(
                                Run.status == "RUNNING",
                                Run.lease_expires_at.isnot(None),
                                Run.lease_expires_at <= now,
                            ),
                        )
                    )
                    .order_by(Run.created_at.asc()).limit(1)
                )
            ).scalars().first()
            if row is None:
                return False
            run_id = str(row.id)
        executor = RunExecutor(
            self._factory,
            llm_call=self._llm_call,
            review_llm_call=self._review_llm_call,
            tool_executor=self._tool_executor,
            worker_id=self._worker_id,
        )
        try:
            await executor.execute(run_id, resume=True)
        except RunError as exc:
            if exc.code not in ("RUN_LEASED", "STATE_CONFLICT"):
                logger.warning("后台领取/执行 Run 失败: run_id=%s error=%s", run_id, exc)
                await asyncio.sleep(self._poll_interval)
        except Exception as exc:  # noqa: BLE001 - 恢复失败记录后继续轮询
            logger.warning("后台执行 Run 失败: run_id=%s error=%s", run_id, exc)
            await asyncio.sleep(self._poll_interval)
        return True

    async def _process_one_finalization(self) -> bool:
        now = datetime.now(UTC)
        async with self._factory() as db:
            # SUCCEEDED 且 lease_expires_at 非空 = 存在非核心失败阶段等待到期重试；正常完成的 SUCCEEDED 不再捞起
            row = (
                await db.execute(
                    select(Finalization)
                    .where(
                        or_(
                            and_(
                                Finalization.status == "PENDING",
                                or_(Finalization.lease_expires_at.is_(None), Finalization.lease_expires_at <= now),
                            ),
                            and_(
                                Finalization.status == "SUCCEEDED",
                                Finalization.lease_expires_at.isnot(None),
                                Finalization.lease_expires_at <= now,
                            ),
                        )
                    )
                    .order_by(Finalization.created_at.asc())
                    .limit(1)
                )
            ).scalars().first()
            if row is None:
                return False
            fid = str(row.id)
        try:
            await finalization_service.execute_finalization(
                self._factory, fid,
                project_wiki_processor=self._project_wiki_processor,
                candidate_detector=self._candidate_detector,
                usage_aggregator=self._usage_aggregator,
                lease_owner=self._worker_id,
            )
        except FinalizationError as exc:
            if exc.code != "STATE_CONFLICT":
                logger.warning("后台执行 Finalization 失败: finalization_id=%s error=%s", fid, exc)
                await asyncio.sleep(self._poll_interval)
        except Exception as exc:  # noqa: BLE001
            logger.warning("后台执行 Finalization 失败: finalization_id=%s error=%s", fid, exc)
            await asyncio.sleep(self._poll_interval)
        return True
