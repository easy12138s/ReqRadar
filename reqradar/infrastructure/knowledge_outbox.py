"""ReqRadar 运行时知识沉淀 Outbox 与投递 worker。

所有权：outbox 属于 ReqRadar 运行时业务表（`public.knowledge_outbox`），只负责可靠投递，
不维护知识/审批状态；knowledge-service 不直接读写该表。

投递语义：
- `operation_id` 作为跨重试幂等键（knowledge-service 端返回同一批次）；
- pending → processing → delivered / pending(retry) / dead_letter；
- 超过 `max_retries` 或 4xx 永久错误进入 `dead_letter`；支持人工重投与过期清理；
- 后台 worker 轮询投递；processing 超时（worker 崩溃）可被重新认领。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.infrastructure.knowledge import (
    KnowledgeServiceClient,
    KnowledgeServiceError,
    build_service_principal,
)
from reqradar.kernel.models import KnowledgeOutbox

logger = logging.getLogger("reqradar.infrastructure.knowledge_outbox")

OUTBOX_DELIVERIES: Any = None
OUTBOX_DEAD_LETTER_ALERTS: Any = None
OUTBOX_REQUEUES: Any = None
OUTBOX_CLEANUP: Any = None
try:  # 指标可选：未安装 prometheus_client 时降级 no-op
    from prometheus_client import Counter

    OUTBOX_DELIVERIES = Counter(
        "reqradar_knowledge_outbox_deliveries_total",
        "knowledge_outbox 投递结果计数",
        ["status"],
    )
    OUTBOX_DEAD_LETTER_ALERTS = Counter(
        "reqradar_knowledge_outbox_dead_letter_alerts_total",
        "knowledge_outbox 进入 dead_letter 的告警计数",
    )
    OUTBOX_REQUEUES = Counter(
        "reqradar_knowledge_outbox_requeues_total",
        "knowledge_outbox 人工重投次数",
    )
    OUTBOX_CLEANUP = Counter(
        "reqradar_knowledge_outbox_cleanup_total",
        "knowledge_outbox 过期清理计数",
        ["action"],
    )
except Exception:  # pragma: no cover - 可选依赖
    pass


def _inc(metric, *labels: str) -> None:
    if metric is None:
        return
    try:
        if labels:
            metric.labels(*labels).inc()
        else:
            metric.inc()
    except Exception:  # noqa: BLE001 - 指标失败不影响业务
        pass


DEFAULT_MAX_RETRIES = 5
DEFAULT_STALE_PROCESSING_SECONDS = 300
DEFAULT_BACKOFF_BASE_SECONDS = 60
MAX_BACKOFF_SECONDS = 3600

PrincipalFactory = Callable[[KnowledgeOutbox], Any]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _backoff_seconds(retry_count: int) -> int:
    return min(DEFAULT_BACKOFF_BASE_SECONDS * (2 ** max(retry_count - 1, 0)), MAX_BACKOFF_SECONDS)


async def enqueue_outbox(
    session: AsyncSession,
    *,
    project_id: uuid.UUID | str,
    operation_id: str,
    payload: dict[str, Any],
    session_id: uuid.UUID | str | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    expires_at: datetime | None = None,
) -> KnowledgeOutbox:
    """写入一条 outbox 记录（同一 operation_id 幂等返回既有行）。

    不 commit，由调用方与业务事务一起提交。
    """
    existing = (
        await session.execute(
            select(KnowledgeOutbox).where(KnowledgeOutbox.operation_id == operation_id)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    pid = project_id if isinstance(project_id, uuid.UUID) else uuid.UUID(str(project_id))
    sid: uuid.UUID | None
    if session_id is None:
        sid = None
    else:
        try:
            sid = session_id if isinstance(session_id, uuid.UUID) else uuid.UUID(str(session_id))
        except (ValueError, TypeError):
            sid = None
    item = KnowledgeOutbox(
        id=uuid.uuid4(),
        project_id=pid,
        session_id=sid,
        operation_id=operation_id,
        payload=payload,
        status="pending",
        retry_count=0,
        max_retries=max_retries,
        next_retry_at=_utcnow(),
        last_error=None,
        expires_at=expires_at,
    )
    session.add(item)
    await session.flush()
    return item


async def claim_pending_item(
    session_factory: Any,
    *,
    now: datetime | None = None,
    stale_after_seconds: int = DEFAULT_STALE_PROCESSING_SECONDS,
) -> KnowledgeOutbox | None:
    """认领一条到期 pending（或超时 processing）任务并置为 processing。"""
    current = now or _utcnow()
    stale_before = current - timedelta(seconds=stale_after_seconds)
    async with session_factory() as session:
        # 回收崩溃 worker 遗留的 processing 行
        await session.execute(
            update(KnowledgeOutbox)
            .where(
                KnowledgeOutbox.status == "processing",
                KnowledgeOutbox.updated_at <= stale_before,
            )
            .values(
                status="pending",
                next_retry_at=current,
                updated_at=current,
            )
        )
        stmt = (
            select(KnowledgeOutbox)
            .where(
                KnowledgeOutbox.status == "pending",
                or_(
                    KnowledgeOutbox.next_retry_at.is_(None),
                    KnowledgeOutbox.next_retry_at <= current,
                ),
            )
            .order_by(KnowledgeOutbox.created_at.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        item = (await session.execute(stmt)).scalar_one_or_none()
        if item is None:
            await session.commit()
            return None
        item.status = "processing"
        item.updated_at = current
        await session.commit()
        return item


async def claim_outbox_item(
    session_factory: Any,
    outbox_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> KnowledgeOutbox | None:
    """按 outbox_id 原子认领一条 pending 任务（pending -> processing CAS）。

    立即投递路径必须经本函数认领，避免与后台 OutboxWorker 重复投递同一行。
    """
    current = now or _utcnow()
    async with session_factory() as session:
        result = await session.execute(
            update(KnowledgeOutbox)
            .where(
                KnowledgeOutbox.id == outbox_id,
                KnowledgeOutbox.status == "pending",
            )
            .values(status="processing", updated_at=current)
        )
        await session.commit()
        rowcount = int(getattr(result, "rowcount", 0) or 0)
        if rowcount <= 0:
            return None
        return await session.get(KnowledgeOutbox, outbox_id)


async def deliver_item(
    session_factory: Any,
    item: KnowledgeOutbox,
    client: KnowledgeServiceClient,
    *,
    principal_factory: PrincipalFactory | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """投递单条 outbox 任务并落库结果（成功/重试/dead_letter）。"""
    current = now or _utcnow()
    if principal_factory is not None:
        principal = principal_factory(item)
    else:
        principal = build_service_principal(
            actor_id="system:analysis-outbox",
            project_id=item.project_id,
            role="service",
            caller_service="cognitive-rt",
        )
    payload = item.payload or {}
    items = payload.get("items") or []
    batch_type = payload.get("batch_type") or "submit_knowledge"

    try:
        if batch_type == "sync_requirement":
            result = await _deliver_requirement_sync(client, principal, item, payload, items)
        else:
            if not items:
                raise KnowledgeServiceError(
                    "outbox payload 缺少 items",
                    status_code=400,
                    code="INVALID_OUTBOX_PAYLOAD",
                )
            result = await client.submit(
                principal,
                project_id=str(item.project_id),
                operation_id=item.operation_id,
                items=items,
                batch_type=batch_type,
                submission_id=payload.get("submission_id"),
            )
    except KnowledgeServiceError as exc:
        error_message = f"{exc.code}: {exc.message}"[:2000]
        permanent = exc.status_code in (400, 401, 403, 404, 422)
        retry_count = int(item.retry_count or 0) + 1
        dead = permanent or retry_count >= int(item.max_retries or DEFAULT_MAX_RETRIES)
        async with session_factory() as session:
            row = await session.get(KnowledgeOutbox, item.id)
            if row is not None and row.status == "processing":
                row.retry_count = retry_count
                row.last_error = error_message
                row.updated_at = current
                if dead:
                    row.status = "dead_letter"
                    row.next_retry_at = None
                else:
                    row.status = "pending"
                    row.next_retry_at = current + timedelta(seconds=_backoff_seconds(retry_count))
                await session.commit()
            elif row is not None:
                return {
                    "outbox_id": str(item.id),
                    "operation_id": item.operation_id,
                    "status": row.status,
                    "retry_count": int(row.retry_count or 0),
                    "error": row.last_error or error_message,
                }
        if dead:
            logger.error(
                "OUTBOX_DEAD_LETTER_ALERT: id=%s operation_id=%s retry=%d error=%s",
                item.id,
                item.operation_id,
                retry_count,
                error_message,
            )
            _inc(OUTBOX_DEAD_LETTER_ALERTS)
        else:
            logger.info(
                "outbox retry scheduled: id=%s retry=%d error=%s",
                item.id,
                retry_count,
                error_message,
            )
        _inc(OUTBOX_DELIVERIES, "dead_letter" if dead else "pending")
        return {
            "outbox_id": str(item.id),
            "operation_id": item.operation_id,
            "status": "dead_letter" if dead else "pending",
            "retry_count": retry_count,
            "error": error_message,
        }
    except Exception as exc:  # noqa: BLE001 - 未知异常按可重试处理
        error_message = f"{type(exc).__name__}: {exc}"[:2000]
        retry_count = int(item.retry_count or 0) + 1
        dead = retry_count >= int(item.max_retries or DEFAULT_MAX_RETRIES)
        async with session_factory() as session:
            row = await session.get(KnowledgeOutbox, item.id)
            if row is not None and row.status == "processing":
                row.retry_count = retry_count
                row.last_error = error_message
                row.updated_at = current
                row.status = "dead_letter" if dead else "pending"
                row.next_retry_at = (
                    None if dead else current + timedelta(seconds=_backoff_seconds(retry_count))
                )
                await session.commit()
            elif row is not None:
                return {
                    "outbox_id": str(item.id),
                    "operation_id": item.operation_id,
                    "status": row.status,
                    "retry_count": int(row.retry_count or 0),
                    "error": row.last_error or error_message,
                }
        _inc(OUTBOX_DELIVERIES, "dead_letter" if dead else "pending")
        if dead:
            logger.error(
                "OUTBOX_DEAD_LETTER_ALERT: id=%s operation_id=%s retry=%d error=%s",
                item.id,
                item.operation_id,
                retry_count,
                error_message,
            )
            _inc(OUTBOX_DEAD_LETTER_ALERTS)
        return {
            "outbox_id": str(item.id),
            "operation_id": item.operation_id,
            "status": "dead_letter" if dead else "pending",
            "retry_count": retry_count,
            "error": error_message,
        }

    async with session_factory() as session:
        row = await session.get(KnowledgeOutbox, item.id)
        if row is not None and row.status == "processing":
            row.status = "delivered"
            row.retry_count = int(row.retry_count or 0)
            row.last_error = None
            row.next_retry_at = None
            row.updated_at = current
            await session.commit()
        elif row is not None:
            return {
                "outbox_id": str(item.id),
                "operation_id": item.operation_id,
                "status": row.status,
                "result": result,
            }
    _inc(OUTBOX_DELIVERIES, "delivered")
    return {
        "outbox_id": str(item.id),
        "operation_id": item.operation_id,
        "status": "delivered",
        "result": result,
    }


async def _deliver_requirement_sync(
    client: KnowledgeServiceClient,
    principal: Any,
    item: KnowledgeOutbox,
    payload: dict[str, Any],
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Requirement 投影同步：走 knowledge-service `/requirements/sync` 幂等 upsert。

    复用 outbox 的可靠投递与 operation_id 幂等键，但不再走通用 submit 批次，
    以确保同一 external_id 的更新/归档与 supersedes/version_of 关系按同步规则处理。
    """
    sync_data = payload.get("requirement_sync")
    if isinstance(sync_data, dict) and sync_data.get("external_id"):
        external_id = str(sync_data["external_id"])
        requirement = {
            key: value
            for key, value in sync_data.items()
            if key not in {"external_id", "archived"} and value is not None
        }
        archived = bool(sync_data.get("archived"))
    else:
        if not items or not isinstance(items[0], dict):
            raise KnowledgeServiceError(
                "sync_requirement outbox payload 缺少 items/requirement_sync",
                status_code=400,
                code="INVALID_OUTBOX_PAYLOAD",
            )
        raw_item = items[0]
        raw_payload_obj = raw_item.get("payload")
        raw_payload: dict[str, Any] = raw_payload_obj if isinstance(raw_payload_obj, dict) else {}
        props_obj = raw_payload.get("properties")
        props: dict[str, Any] = props_obj if isinstance(props_obj, dict) else {}
        source_obj = raw_payload.get("source")
        source: dict[str, Any] = source_obj if isinstance(source_obj, dict) else {}
        external_id = str(
            props.get("external_id")
            or source.get("release_id")
            or source.get("document_id")
            or raw_payload.get("external_id")
            or ""
        ).strip()
        if not external_id:
            raise KnowledgeServiceError(
                "sync_requirement payload 缺少 external_id",
                status_code=400,
                code="INVALID_OUTBOX_PAYLOAD",
            )
        archived = bool(payload.get("archived"))
        requirement = {
            "title": raw_payload.get("title"),
            "content": raw_payload.get("content"),
            "priority": props.get("priority"),
            "module": props.get("module"),
            "source_doc": props.get("source_doc"),
            "source_ref": source.get("source_ref"),
            "version": props.get("version"),
            "acceptance_criteria": props.get("acceptance_criteria")
            or raw_payload.get("acceptance_criteria"),
            "tags": raw_payload.get("tags") or [],
            "release_id": source.get("release_id"),
            "document_id": source.get("document_id"),
            "doc_ref": source.get("doc_ref"),
            "doc_refs": source.get("doc_refs"),
            "evidence": source.get("evidence"),
            "related_relations": raw_payload.get("related_relations")
            or props.get("related_relations"),
            "analysis_session_id": raw_payload.get("analysis_session_id")
            or source.get("analysis_session_id"),
            "requirement_key": raw_payload.get("requirement_key") or source.get("requirement_key"),
            "source_document_id": props.get("source_document_id")
            or source.get("source_document_id"),
            "supersedes_external_id": source.get("supersedes_external_id")
            or props.get("supersedes_external_id"),
            "version_of_external_id": source.get("version_of_external_id")
            or props.get("version_of_external_id"),
        }
        requirement = {key: value for key, value in requirement.items() if value is not None}
    return await client.sync_requirement(
        principal,
        project_id=str(item.project_id),
        operation_id=item.operation_id,
        external_id=external_id,
        requirement=requirement,
        archived=archived,
        auto_approve=True,
    )


async def process_outbox_batch(
    session_factory: Any,
    client: KnowledgeServiceClient,
    *,
    limit: int = 20,
    principal_factory: PrincipalFactory | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """投递至多 limit 条到期 outbox 任务，返回计数与结果列表。"""
    results: list[dict[str, Any]] = []
    for _ in range(max(1, int(limit))):
        item = await claim_pending_item(session_factory, now=now)
        if item is None:
            break
        results.append(
            await deliver_item(
                session_factory,
                item,
                client,
                principal_factory=principal_factory,
                now=now,
            )
        )
    counts: dict[str, int] = {"delivered": 0, "pending": 0, "dead_letter": 0}
    for result in results:
        counts[result["status"]] = counts.get(result["status"], 0) + 1
    return {"processed": len(results), "counts": counts, "results": results}


async def requeue_dead_letter(
    session: AsyncSession,
    outbox_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> KnowledgeOutbox:
    """人工重投 dead_letter 任务（重置重试计数与下次投递时间）。"""
    current = now or _utcnow()
    item = await session.get(KnowledgeOutbox, outbox_id, with_for_update=True)
    if item is None:
        raise LookupError("outbox 记录不存在")
    if item.status != "dead_letter":
        raise ValueError(f"仅 dead_letter 可人工重投，当前状态: {item.status}")
    item.status = "pending"
    item.retry_count = 0
    item.next_retry_at = current
    item.last_error = None
    item.updated_at = current
    if item.expires_at is not None and item.expires_at <= current:
        item.expires_at = current + timedelta(days=7)
    await session.commit()
    _inc(OUTBOX_REQUEUES)
    return item


async def cleanup_expired_outbox(
    session: AsyncSession,
    *,
    now: datetime | None = None,
) -> dict[str, int]:
    """过期清理：过期未完成置 dead_letter；过期已终态物理删除。"""
    current = now or _utcnow()
    # 先清理已终态的过期行，再把过期未完成行标记 dead_letter（保留可审计/人工处置）
    expired_final = await session.execute(
        delete(KnowledgeOutbox).where(
            KnowledgeOutbox.expires_at.is_not(None),
            KnowledgeOutbox.expires_at <= current,
            KnowledgeOutbox.status.in_(["delivered", "dead_letter"]),
        )
    )
    expired_pending = await session.execute(
        update(KnowledgeOutbox)
        .where(
            KnowledgeOutbox.expires_at.is_not(None),
            KnowledgeOutbox.expires_at <= current,
            KnowledgeOutbox.status.in_(["pending", "processing"]),
        )
        .values(
            status="dead_letter",
            last_error="expired",
            next_retry_at=None,
            updated_at=current,
        )
    )
    await session.commit()
    marked = int(getattr(expired_pending, "rowcount", 0) or 0)
    deleted = int(getattr(expired_final, "rowcount", 0) or 0)
    if marked:
        _inc(OUTBOX_CLEANUP, "marked_dead_letter")
    if deleted:
        _inc(OUTBOX_CLEANUP, "deleted")
    return {
        "marked_dead_letter": marked,
        "deleted": deleted,
    }


async def outbox_stats(
    session: AsyncSession, *, project_id: uuid.UUID | None = None
) -> dict[str, int]:
    stmt = select(KnowledgeOutbox.status, func.count()).group_by(KnowledgeOutbox.status)
    if project_id is not None:
        stmt = stmt.where(KnowledgeOutbox.project_id == project_id)
    result = await session.execute(stmt)
    stats = {status: int(count) for status, count in result.all()}
    for key in ("pending", "processing", "delivered", "dead_letter"):
        stats.setdefault(key, 0)
    stats["dead_letter_alert"] = 1 if stats["dead_letter"] > 0 else 0
    return stats


class OutboxWorker:
    """后台 outbox 轮询 worker（单实例内 asyncio 任务）。"""

    def __init__(
        self,
        session_factory: Any,
        client: KnowledgeServiceClient,
        *,
        interval_seconds: float = 5.0,
        batch_limit: int = 20,
        principal_factory: PrincipalFactory | None = None,
        cleanup_every_ticks: int = 60,
    ) -> None:
        self._session_factory = session_factory
        self._client = client
        self._interval = max(0.1, float(interval_seconds))
        self._batch_limit = batch_limit
        self._principal_factory = principal_factory
        self._cleanup_every_ticks = max(1, cleanup_every_ticks)
        self._task: asyncio.Task[Any] | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if self.running:
            return
        self._task = asyncio.create_task(self._run(), name="knowledge-outbox-worker")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def _run(self) -> None:
        tick = 0
        while True:
            try:
                await process_outbox_batch(
                    self._session_factory,
                    self._client,
                    limit=self._batch_limit,
                    principal_factory=self._principal_factory,
                )
                tick += 1
                if tick % self._cleanup_every_ticks == 0:
                    async with self._session_factory() as session:
                        await cleanup_expired_outbox(session)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - worker 不因单轮异常退出
                logger.warning("outbox worker tick failed: %s", exc)
            await asyncio.sleep(self._interval)
