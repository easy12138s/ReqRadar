"""向量重嵌后台任务管理（异步任务化 reindex）。

ReqRadar 适配（相对 MemLake gateway/background_tasks.py）：
- 移出 gateway：不再依赖 FastMCP/gateway.dependencies，session factory 与
  embedding client 通过参数注入（默认使用 knowledge_svc.db.session.AsyncSessionLocal
  与 get_embedding_client()）；
- 保留 DB 原子抢占（pending → running CAS）、孤儿任务对账、节点级补向量。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import CursorResult, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.config import get_settings
from reqradar.knowledge_svc.db.session import AsyncSessionLocal
from reqradar.knowledge_svc.embedding.client import EmbeddingClient, get_embedding_client
from reqradar.knowledge_svc.indexing.models import (
    TASK_STATUS_DONE,
    TASK_STATUS_FAILED,
    TASK_STATUS_PENDING,
    TASK_STATUS_RUNNING,
    ReindexTask,
)
from reqradar.knowledge_svc.knowledge.repository import (
    batch_regenerate_vectors,
    count_nodes_by_project,
    get_nodes_by_ids,
    list_nodes_by_project,
)
from reqradar.knowledge_svc.observability.metrics import REINDEX_TASKS

logger = logging.getLogger("reqradar.knowledge_svc.indexing.background_tasks")

# 持有进行中 asyncio.Task 引用，防止被 GC；完成后由 done_callback 自动移除。
ACTIVE_TASKS: set[asyncio.Task[Any]] = set()

DEFAULT_BATCH_SIZE = 50

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _default_session_factory() -> AbstractAsyncContextManager[AsyncSession]:
    return AsyncSessionLocal()


def _resolve_embedding(embedding_client: EmbeddingClient | None) -> EmbeddingClient:
    return embedding_client if embedding_client is not None else get_embedding_client()


# ============================================================================
# 任务 CRUD（落库）
# ============================================================================


async def create_task_record(
    project_id: uuid.UUID | None,
    actor: str,
    target_node_ids: list[uuid.UUID] | None = None,
    *,
    session_factory: SessionFactory | None = None,
) -> uuid.UUID:
    """插入一条 pending 任务记录，返回 task_id。"""
    factory = session_factory or _default_session_factory
    task_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            ReindexTask(
                id=task_id,
                project_id=project_id,
                status=TASK_STATUS_PENDING,
                created_by=actor,
                target_node_ids=target_node_ids,
            )
        )
        await session.commit()
    return task_id


async def get_task_record(
    task_id: uuid.UUID,
    *,
    session_factory: SessionFactory | None = None,
) -> ReindexTask | None:
    """按 task_id 查询任务记录（只读）。"""
    factory = session_factory or _default_session_factory
    async with factory() as session:
        result = await session.execute(select(ReindexTask).where(ReindexTask.id == task_id))
        return result.scalar_one_or_none()


async def get_task_status_counts(session: AsyncSession) -> dict[str, int]:
    """重嵌任务按状态计数（只读）。"""
    result = await session.execute(
        select(ReindexTask.status, func.count()).group_by(ReindexTask.status)
    )
    return {status: int(cnt) for status, cnt in result.all()}


async def find_running_task(
    project_id: uuid.UUID | None,
    *,
    session_factory: SessionFactory | None = None,
) -> ReindexTask | None:
    """查与请求范围冲突的 pending/running 范围任务，排除指定节点补向量任务。"""
    factory = session_factory or _default_session_factory
    async with factory() as session:
        stmt = select(ReindexTask).where(
            ReindexTask.target_node_ids.is_(None),
            ReindexTask.status.in_([TASK_STATUS_PENDING, TASK_STATUS_RUNNING]),
        )
        if project_id is not None:
            stmt = stmt.where(
                or_(
                    ReindexTask.project_id == project_id,
                    ReindexTask.project_id.is_(None),
                )
            )
        result = await session.execute(stmt.order_by(ReindexTask.created_at.desc()))
        return result.scalars().first()


async def _patch_task(
    task_id: uuid.UUID,
    *,
    session_factory: SessionFactory | None = None,
    **fields: Any,
) -> None:
    """补丁式更新任务字段（统一带 updated_at）。独立事务。"""
    fields["updated_at"] = datetime.now(UTC)
    factory = session_factory or _default_session_factory
    async with factory() as session:
        await session.execute(update(ReindexTask).where(ReindexTask.id == task_id).values(**fields))
        await session.commit()


async def _claim_task(
    task_id: uuid.UUID,
    *,
    session_factory: SessionFactory | None = None,
) -> bool:
    """DB 抢占：将 pending 任务置为 running（条件更新，多 worker 互斥）。"""
    factory = session_factory or _default_session_factory
    async with factory() as session:
        result = await session.execute(
            update(ReindexTask)
            .where(
                ReindexTask.id == task_id,
                ReindexTask.status == TASK_STATUS_PENDING,
            )
            .values(
                status=TASK_STATUS_RUNNING,
                started_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
        await session.commit()
        return int(cast("CursorResult[Any]", result).rowcount) > 0


# ============================================================================
# 后台 worker
# ============================================================================


async def _reindex_worker(
    project_id: uuid.UUID | None,
    task_id: uuid.UUID,
    actor: str,
    batch_size: int,
    embedding_client: EmbeddingClient,
    session_factory: SessionFactory | None = None,
) -> None:
    """后台重嵌协程：分页遍历 approved 节点，批量向量化并写回。"""
    factory = session_factory or _default_session_factory
    try:
        claimed = await _claim_task(task_id, session_factory=factory)
        if not claimed:
            logger.info("reindex task %s 已被其它 worker 认领，跳过执行", task_id)
            return

        task = await get_task_record(task_id, session_factory=factory)
        if task is not None and task.target_node_ids:
            await _embed_specific_nodes(
                task, task_id, actor, batch_size, embedding_client, session_factory=factory
            )
            return

        async with factory() as session:
            total = await count_nodes_by_project(session, project_id=project_id, status="approved")
        await _patch_task(task_id, session_factory=factory, total=total)

        processed = 0
        offset = 0
        while True:
            async with factory() as session:
                nodes = await list_nodes_by_project(
                    session,
                    project_id=project_id,
                    status="approved",
                    limit=batch_size,
                    offset=offset,
                    order_by="id",
                )
                if not nodes:
                    break
                await batch_regenerate_vectors(
                    session,
                    embedding_client=embedding_client,
                    nodes=nodes,
                    actor=actor,
                )
                await session.commit()
            processed += len(nodes)
            await _patch_task(
                task_id, session_factory=factory, processed=processed, reindexed=processed
            )
            offset += batch_size

        await _patch_task(
            task_id,
            session_factory=factory,
            status=TASK_STATUS_DONE,
            reindexed=processed,
            finished_at=datetime.now(UTC),
        )
        logger.info("reindex task %s done: project=%s reindexed=%d", task_id, project_id, processed)
        REINDEX_TASKS.labels(status="done").inc()
    except Exception as exc:  # noqa: BLE001
        logger.exception("reindex task %s failed: %s", task_id, exc)
        await _patch_task(
            task_id,
            session_factory=factory,
            status=TASK_STATUS_FAILED,
            error=str(exc)[:2000],
            finished_at=datetime.now(UTC),
        )
        REINDEX_TASKS.labels(status="failed").inc()


async def _embed_specific_nodes(
    task: ReindexTask,
    task_id: uuid.UUID,
    actor: str,
    batch_size: int,
    embedding_client: EmbeddingClient,
    *,
    session_factory: SessionFactory,
) -> None:
    """节点级嵌入协程：仅嵌入 task.target_node_ids 指定的节点。"""
    node_ids = list(task.target_node_ids or [])
    total = len(node_ids)
    await _patch_task(task_id, session_factory=session_factory, total=total)

    processed = 0
    for i in range(0, total, batch_size):
        batch_ids = node_ids[i : i + batch_size]
        async with session_factory() as session:
            nodes = await get_nodes_by_ids(
                session,
                node_ids=batch_ids,
                status="approved",
                project_id=task.project_id,
            )
            if nodes:
                await batch_regenerate_vectors(
                    session,
                    embedding_client=embedding_client,
                    nodes=nodes,
                    actor=actor,
                )
                await session.commit()
            processed += len(batch_ids)
        await _patch_task(
            task_id, session_factory=session_factory, processed=processed, reindexed=processed
        )

    await _patch_task(
        task_id,
        session_factory=session_factory,
        status=TASK_STATUS_DONE,
        reindexed=processed,
        finished_at=datetime.now(UTC),
    )
    logger.info(
        "embed-nodes task %s done: project=%s embedded=%d",
        task_id,
        task.project_id,
        processed,
    )
    REINDEX_TASKS.labels(status="embed_done").inc()


def _spawn_worker(
    project_id: uuid.UUID | None,
    task_id: uuid.UUID,
    actor: str,
    batch_size: int,
    embedding_client: EmbeddingClient,
    session_factory: SessionFactory | None = None,
) -> asyncio.Task[Any]:
    task = asyncio.create_task(
        _reindex_worker(project_id, task_id, actor, batch_size, embedding_client, session_factory)
    )
    ACTIVE_TASKS.add(task)
    task.add_done_callback(ACTIVE_TASKS.discard)
    return task


async def _start_task(
    project_id: uuid.UUID,
    actor: str,
    batch_size: int | None,
    *,
    target_node_ids: list[uuid.UUID] | None,
    session_factory: SessionFactory | None = None,
    embedding_client: EmbeddingClient | None = None,
) -> tuple[uuid.UUID, int]:
    size = batch_size or DEFAULT_BATCH_SIZE
    factory = session_factory or _default_session_factory
    client = _resolve_embedding(embedding_client)
    task_id = await create_task_record(
        project_id, actor, target_node_ids=target_node_ids, session_factory=factory
    )
    _spawn_worker(project_id, task_id, actor, size, client, factory)
    REINDEX_TASKS.labels(status="started").inc()
    return task_id, size


async def start_embed_nodes_task(
    project_id: uuid.UUID,
    node_ids: list[uuid.UUID],
    actor: str,
    batch_size: int | None = None,
    *,
    session_factory: SessionFactory | None = None,
    embedding_client: EmbeddingClient | None = None,
) -> uuid.UUID:
    """异步提交「仅嵌入指定节点」任务（审批通过后延迟补向量）。"""
    if not node_ids:
        raise ValueError("start_embed_nodes_task: node_ids 不能为空")
    task_id, _ = await _start_task(
        project_id,
        actor,
        batch_size,
        target_node_ids=list(node_ids),
        session_factory=session_factory,
        embedding_client=embedding_client,
    )
    logger.info(
        "embed-nodes task %s started: project=%s node_count=%d",
        task_id,
        project_id,
        len(node_ids),
    )
    return task_id


async def start_reindex_task(
    project_id: uuid.UUID | None,
    actor: str,
    batch_size: int | None = None,
    *,
    session_factory: SessionFactory | None = None,
    embedding_client: EmbeddingClient | None = None,
) -> uuid.UUID:
    """异步提交项目/全库重嵌任务。"""
    if project_id is not None:
        task_id, size = await _start_task(
            project_id,
            actor,
            batch_size,
            target_node_ids=None,
            session_factory=session_factory,
            embedding_client=embedding_client,
        )
    else:
        # 全库重嵌：复用 _start_task（project_id 允许 None）
        size = batch_size or DEFAULT_BATCH_SIZE
        factory = session_factory or _default_session_factory
        client = _resolve_embedding(embedding_client)
        task_id = await create_task_record(
            None, actor, target_node_ids=None, session_factory=factory
        )
        _spawn_worker(None, task_id, actor, size, client, factory)
        REINDEX_TASKS.labels(status="started").inc()
    logger.info("reindex task %s started: project=%s batch_size=%d", task_id, project_id, size)
    return task_id


async def reconcile_orphan_tasks(
    *,
    session_factory: SessionFactory | None = None,
    embedding_client: EmbeddingClient | None = None,
) -> int:
    """启动期处理残留的 pending/running 任务。"""
    factory = session_factory or _default_session_factory
    async with factory() as session:
        result = await session.execute(
            select(ReindexTask).where(
                ReindexTask.status.in_([TASK_STATUS_PENDING, TASK_STATUS_RUNNING])
            )
        )
        tasks = result.scalars().all()

    reconciled = 0
    client = _resolve_embedding(embedding_client)
    for t in tasks:
        if t.target_node_ids:
            await _patch_task(
                t.id,
                session_factory=factory,
                status=TASK_STATUS_PENDING,
                error=None,
                finished_at=None,
            )
            _spawn_worker(t.project_id, t.id, t.created_by, DEFAULT_BATCH_SIZE, client, factory)
        else:
            await _patch_task(
                t.id,
                session_factory=factory,
                status=TASK_STATUS_FAILED,
                error="服务器重启前 worker 未结束，已置为失败，请重新发起",
                finished_at=datetime.now(UTC),
            )
        reconciled += 1
    logger.info("reconciled %d orphan reindex tasks", reconciled)
    return reconciled


async def reconcile_missing_embeddings(
    *,
    session_factory: SessionFactory | None = None,
    embedding_client: EmbeddingClient | None = None,
    limit: int = 2000,
) -> int:
    """扫描 approved 但缺少当前签名向量的节点并自动提交补向量任务。

    覆盖两类故障：审批后入队失败（_safe_enqueue_embed 吞异常/进程崩溃）以及
    embedding 模型切换后旧签名向量被隔离；启动时与周期任务都会调用。
    """
    from reqradar.knowledge_svc.embedding.consistency import get_active_embedding_signature
    from reqradar.knowledge_svc.knowledge.models import KnowledgeNode, NodeEmbedding

    factory = session_factory or _default_session_factory
    settings = get_settings()
    profile = settings.EMBEDDING_PROFILE
    signature = get_active_embedding_signature(settings)
    has_current = exists(
        select(NodeEmbedding.id).where(
            NodeEmbedding.node_id == KnowledgeNode.id,
            NodeEmbedding.profile_id == profile,
            NodeEmbedding.model_signature == signature,
            NodeEmbedding.content_vector.isnot(None),
        )
    )
    async with factory() as session:
        rows = (
            await session.execute(
                select(KnowledgeNode.id, KnowledgeNode.project_id)
                .where(
                    KnowledgeNode.status == "approved",
                    KnowledgeNode.is_deleted.is_(False),
                    ~has_current,
                )
                .order_by(KnowledgeNode.created_at.asc())
                .limit(max(1, int(limit)))
            )
        ).all()
        queued_rows = (
            await session.execute(
                select(ReindexTask.target_node_ids).where(
                    ReindexTask.status.in_([TASK_STATUS_PENDING, TASK_STATUS_RUNNING]),
                    ReindexTask.target_node_ids.isnot(None),
                )
            )
        ).all()
    queued: set[uuid.UUID] = set()
    for (node_ids,) in queued_rows:
        queued.update(node_ids or [])
    grouped: dict[uuid.UUID, list[uuid.UUID]] = {}
    for node_id, project_id in rows:
        if node_id in queued:
            continue
        grouped.setdefault(project_id, []).append(node_id)
    if not grouped:
        return 0
    client = _resolve_embedding(embedding_client)
    queued_count = 0
    for project_id, node_ids in grouped.items():
        try:
            await start_embed_nodes_task(
                project_id,
                node_ids,
                actor="system:embed-reconcile",
                session_factory=factory,
                embedding_client=client,
            )
            queued_count += len(node_ids)
        except Exception as exc:  # noqa: BLE001 - 单项目失败不影响其它项目
            logger.warning("reconcile_missing_embeddings project=%s failed: %s", project_id, exc)
    if queued_count:
        logger.info("reconcile_missing_embeddings queued %d nodes", queued_count)
    return queued_count
