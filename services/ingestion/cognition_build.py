"""项目认知构建 worker — 异步执行代码索引/依赖/Git/关联/治理步骤。"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import socket
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognition.tasks import touch_task_step, write_operation_audit
from reqradar.ingestion.linking import build_requirement_links
from reqradar.ingestion.sources import cleanup_source_tree, materialize_source
from reqradar.kernel.models import (
    CodeDependency,
    CodeModule,
    CognitionBuildStep,
    CognitionBuildTask,
    GitCommit,
    Project,
    ProjectSource,
    RequirementCodeLink,
)

logger = logging.getLogger(__name__)

LEASE_SECONDS = 3600


def _parse_heartbeat_interval() -> float:
    raw = os.environ.get("COGNITION_BUILD_HEARTBEAT_SECONDS", "30")
    try:
        return max(1.0, float(raw))
    except (TypeError, ValueError):
        logger.warning(
            "COGNITION_BUILD_HEARTBEAT_SECONDS 非法(%r)，回退默认 30s", raw
        )
        return 30.0


HEARTBEAT_INTERVAL_SECONDS = _parse_heartbeat_interval()


class _LeaseAbortedError(RuntimeError):
    """handler 写副作用前发现租约已丢失或任务已取消。"""


def _lease_state(task: CognitionBuildTask | None, lease_owner: str) -> str | None:
    """返回 None 表示仍持有 running 租约；否则返回 cancelled/lost_lease。"""
    if task is None:
        return "lost_lease"
    if task.status == "cancelled":
        return "cancelled"
    if task.status != "running" or task.lease_owner != lease_owner:
        return "lost_lease"
    return None


async def _lock_task(
    session: AsyncSession, task_id: uuid.UUID
) -> CognitionBuildTask | None:
    return await session.get(CognitionBuildTask, task_id, with_for_update=True)


async def _heartbeat_tick(
    session_factory: Any, task_id: uuid.UUID, lease_owner: str
) -> str | None:
    now = datetime.now(UTC)
    async with session_factory() as session:
        result = await session.execute(
            update(CognitionBuildTask)
            .where(
                CognitionBuildTask.id == task_id,
                CognitionBuildTask.status == "running",
                CognitionBuildTask.lease_owner == lease_owner,
            )
            .values(
                lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
                updated_at=now,
            )
        )
        await session.commit()
        if getattr(result, "rowcount", 0) == 1:
            return None
        task = await session.get(CognitionBuildTask, task_id)
        if task is not None and task.status == "cancelled":
            return "cancelled"
        return "lost_lease"


async def _run_handler_with_heartbeat(
    handler: Any,
    *,
    task_id: uuid.UUID,
    lease_owner: str,
    session_factory: Any,
    interval_seconds: float | None = None,
) -> tuple[Any | None, str | None]:
    """执行步骤 handler，同时周期续租并检测取消/租约丢失。

    返回 (handler_result, abort_reason)：
    - abort_reason 为 "cancelled" 或 "lost_lease" 时表示步骤被中断，handler
      的 asyncio 任务已取消，调用方不应再写入 succeeded。
    - 心跳使用带 owner/status 条件的 UPDATE 续租，不会复活已取消或已被新
      worker 接管的租约。
    """
    interval = max(0.01, float(interval_seconds or HEARTBEAT_INTERVAL_SECONDS))
    handler_task = asyncio.create_task(handler())
    stop_heartbeat = asyncio.Event()
    abort_reasons: list[str] = []

    async def _heartbeat_loop() -> None:
        while not stop_heartbeat.is_set():
            try:
                await asyncio.wait_for(stop_heartbeat.wait(), timeout=interval)
                return
            except TimeoutError:
                pass
            try:
                reason = await _heartbeat_tick(session_factory, task_id, lease_owner)
                if reason is not None:
                    abort_reasons.append(reason)
                    handler_task.cancel()
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 心跳失败不终止 handler，下一周期重试
                logger.warning(
                    "cognition build heartbeat failed: task=%s error=%s", task_id, exc
                )

    heartbeat_task = asyncio.create_task(_heartbeat_loop())
    try:
        try:
            result = await handler_task
        except asyncio.CancelledError:
            current = asyncio.current_task()
            outer_cancelled = bool(current is not None and current.cancelling())
            if abort_reasons and not outer_cancelled:
                return None, abort_reasons[0]
            raise
        except Exception:
            if abort_reasons:
                return None, abort_reasons[0]
            raise
        if abort_reasons:
            return None, abort_reasons[0]
        return result, None
    finally:
        stop_heartbeat.set()
        if not heartbeat_task.done():
            heartbeat_task.cancel()
        if not handler_task.done():
            handler_task.cancel()
        # 等待 handler 的 finally/session 清理完成；shield 防止二次取消打断清理。
        cleanup = asyncio.gather(heartbeat_task, handler_task, return_exceptions=True)
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.shield(cleanup)


@contextlib.asynccontextmanager
async def _materialized_source_scope(**kwargs: Any):
    """在线程中物化数据源，并在取消/退出时保证临时目录最终被清理。

    asyncio.to_thread 取消只会停止等待、不会终止底层线程；若取消发生在
    materialize_source 执行期间，由 worker 在线程末尾检测取消标记并自行清理。
    """
    cancel_event = threading.Event()
    lock = threading.Lock()
    state: dict[str, Any] = {"result": None}

    def _worker() -> dict[str, Any] | None:
        materialized = materialize_source(**kwargs)
        with lock:
            if cancel_event.is_set():
                cleanup_now = True
            else:
                state["result"] = materialized
                cleanup_now = False
        if cleanup_now:
            cleanup_source_tree(materialized)
            return None
        return materialized

    thread_task = asyncio.create_task(asyncio.to_thread(_worker))
    materialized: dict[str, Any] | None = None
    try:
        materialized = await thread_task
        yield materialized
    finally:
        with lock:
            cancel_event.set()
            pending = state.get("result")
            if pending is materialized:
                state["result"] = None
        to_cleanup = materialized if materialized is not None else pending
        if to_cleanup is not None:
            await asyncio.shield(asyncio.to_thread(cleanup_source_tree, to_cleanup))


def _worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _tree_revision(root: Path) -> str:
    """为本地/上传等无 Git commit 的数据源生成稳定的目录树版本号。"""
    digest = hashlib.sha256()
    try:
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            stat = path.stat()
            rel = path.relative_to(root).as_posix()
            digest.update(f"{rel}:{stat.st_size}:{stat.st_mtime_ns}\n".encode())
    except OSError:
        return f"tree:{uuid.uuid4().hex}"
    return f"tree:{digest.hexdigest()[:40]}"


def _fake_request(vectorizer: Any, is_postgres: bool) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(vectorizer=vectorizer, is_postgres=is_postgres)
        )
    )


async def claim_next_task(session_factory: Any, worker_id: str | None = None) -> str | None:
    """抢占一个 pending 或租约过期的 running 任务，返回 task_id。"""
    owner = worker_id or _worker_id()
    now = datetime.now(UTC)
    async with session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(CognitionBuildTask)
                    .where(
                        (CognitionBuildTask.status == "pending")
                        | (
                            (CognitionBuildTask.status == "running")
                            & (CognitionBuildTask.lease_expires_at < now)
                        )
                    )
                    .order_by(CognitionBuildTask.created_at.asc())
                    .limit(5)
                )
            )
            .scalars()
            .all()
        )
        for task in rows:
            result = await session.execute(
                update(CognitionBuildTask)
                .where(
                    CognitionBuildTask.id == task.id,
                    (
                        (CognitionBuildTask.status == "pending")
                        | (
                            (CognitionBuildTask.status == "running")
                            & (
                                (CognitionBuildTask.lease_expires_at < now)
                                | CognitionBuildTask.lease_expires_at.is_(None)
                            )
                        )
                    ),
                )
                .values(
                    status="running",
                    lease_owner=owner,
                    lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
                    started_at=task.started_at or now,
                    updated_at=now,
                )
            )
            await session.commit()
            if getattr(result, "rowcount", 0) == 1:
                return str(task.id)
    return None


async def _list_active_sources(session: AsyncSession, project_id: uuid.UUID) -> list[ProjectSource]:
    return list(
        (
            await session.execute(
                select(ProjectSource)
                .where(
                    ProjectSource.project_id == project_id,
                    ProjectSource.is_active.is_(True),
                )
                .order_by(ProjectSource.source_key.asc())
            )
        )
        .scalars()
        .all()
    )


async def _step_index_code(
    project_id: uuid.UUID,
    *,
    session_factory: Any,
    vectorizer: Any,
    is_postgres: bool,
    options: dict[str, Any],
) -> tuple[dict[str, Any], list[str], int, int]:
    from services.ingestion.app import IngestCodeRequest, ingest_code

    async with session_factory() as session:
        sources = await _list_active_sources(session, project_id)
        source_specs = [
            {
                "id": str(s.id),
                "source_key": s.source_key,
                "source_type": s.source_type,
                "location": s.location,
                "pinned_commit": s.pinned_commit,
                "branch": s.branch,
                "include_patterns": list(s.include_patterns or []),
                "exclude_patterns": list(s.exclude_patterns or []),
                "index_git": bool(s.index_git),
            }
            for s in sources
        ]
    if not source_specs:
        raise ValueError("项目未配置启用的数据源（project_sources）")

    per_source: list[dict[str, Any]] = []
    warnings: list[str] = []
    failed = 0
    work_root = Path(os.environ.get("PROJECT_DATA_DIR", "/app/data")) / "projects" / str(
        project_id
    ) / "work"
    for spec in source_specs:
        try:
            async with _materialized_source_scope(
                source_key=spec["source_key"],
                source_type=spec["source_type"],
                location=spec["location"],
                pinned_commit=spec["pinned_commit"],
                branch=spec["branch"],
                work_root=work_root,
            ) as materialized:
                assert materialized is not None
                req = IngestCodeRequest(
                    project_id=str(project_id),
                    repo_path=str(materialized["work_dir"]),
                    source_id=spec["id"],
                    path_prefix=spec["source_key"],
                    include_patterns=spec["include_patterns"] or None,
                    exclude_patterns=spec["exclude_patterns"] or None,
                    max_files=options.get("max_files"),
                    extract_dependencies=bool(options.get("extract_dependencies", True)),
                    embed=bool(options.get("embed_code", True)),
                )
                async with session_factory() as session:
                    response = await ingest_code(
                        req, session, _fake_request(vectorizer, is_postgres)
                    )
                source_commit = materialized["commit"] or _tree_revision(
                    Path(materialized["work_dir"])
                )
                per_source.append(
                    {
                        "source_key": spec["source_key"],
                        "commit": source_commit,
                        "items": response.items_count,
                        "stats": response.stats or {},
                        "dependencies": response.dependencies or {},
                    }
                )
        except Exception as exc:  # noqa: BLE001 - 单源失败记录 warning，继续其他源
            failed += 1
            warnings.append(f"{spec['source_key']}: {type(exc).__name__}: {str(exc)[:200]}")
    if not per_source and source_specs:
        raise RuntimeError("数据源代码索引全部失败: " + "; ".join(warnings[:5]))
    return (
        {"sources": per_source, "indexed_sources": len(per_source), "failed_sources": failed},
        warnings,
        len(source_specs),
        len(per_source),
    )


async def _step_ingest_git(
    project_id: uuid.UUID,
    *,
    session_factory: Any,
    options: dict[str, Any],
) -> tuple[dict[str, Any], list[str], int, int]:
    from services.ingestion.app import IngestGitRequest, ingest_git

    async with session_factory() as session:
        sources = await _list_active_sources(session, project_id)
        source_specs = [
            {
                "id": str(s.id),
                "source_key": s.source_key,
                "source_type": s.source_type,
                "location": s.location,
                "pinned_commit": s.pinned_commit,
                "branch": s.branch,
                "index_git": bool(s.index_git),
            }
            for s in sources
        ]
    per_source: list[dict[str, Any]] = []
    warnings: list[str] = []
    processed = 0
    failed = 0
    max_commits = options.get("git_max_commits")
    work_root = Path(os.environ.get("PROJECT_DATA_DIR", "/app/data")) / "projects" / str(
        project_id
    ) / "work"
    for spec in source_specs:
        if not spec["index_git"]:
            warnings.append(f"{spec['source_key']}: index_git disabled, skipped")
            continue
        location = spec["location"] or ""
        is_git_local = Path(location).exists() and (Path(location) / ".git").exists()
        if spec["source_type"] != "git" and not is_git_local:
            warnings.append(f"{spec['source_key']}: not a git source, skipped")
            continue
        try:
            async with _materialized_source_scope(
                source_key=spec["source_key"],
                source_type=spec["source_type"],
                location=location,
                pinned_commit=spec["pinned_commit"],
                branch=spec["branch"],
                work_root=work_root,
            ) as materialized:
                assert materialized is not None
                git_repo = materialized.get("git_repo_path")
                if not git_repo:
                    warnings.append(f"{spec['source_key']}: no git repository path")
                    processed += 1
                    continue
                req = IngestGitRequest(
                    project_id=str(project_id),
                    repo_path=str(git_repo),
                    source_id=spec["id"],
                    max_commits=int(max_commits) if max_commits else None,
                    rev=materialized.get("commit"),
                )
                async with session_factory() as session:
                    response = await ingest_git(req, session, _fake_request(None, False))
                per_source.append(
                    {
                        "source_key": spec["source_key"],
                        "commit": materialized.get("commit"),
                        "commits": response.items_count,
                    }
                )
                processed += 1
        except Exception as exc:  # noqa: BLE001 - 单源 Git 失败记录 warning，继续其他源
            failed += 1
            warnings.append(f"{spec['source_key']}: {type(exc).__name__}: {str(exc)[:200]}")
            processed += 1
    return (
        {"sources": per_source, "ingested_sources": len(per_source), "failed_sources": failed},
        warnings,
        len(source_specs),
        len(per_source),
    )


async def _fetch_nodes(client: Any, principal: Any, project_id: str, node_type: str) -> list[dict]:
    items: list[dict] = []
    offset = 0
    while True:
        params = {
            "project_id": project_id,
            "node_type": node_type,
            "status": "approved",
            "freshness": "active",
            "limit": 200,
            "offset": offset,
        }
        data = await client.list_nodes(principal, params=params)
        batch = data.get("items") or []
        items.extend(batch)
        if not data.get("has_more") or not batch:
            break
        offset += len(batch)
    return items


async def _step_build_links(
    project_id: uuid.UUID,
    *,
    session_factory: Any,
    knowledge_client: Any,
    task_id: uuid.UUID,
    lease_owner: str,
) -> tuple[dict[str, Any], list[str], int, int]:
    from reqradar.infrastructure.knowledge import build_service_principal

    principal = build_service_principal(
        actor_id="system:cognition-build",
        project_id=project_id,
        caller_service=knowledge_client.service_id,
    )
    requirements = await _fetch_nodes(
        knowledge_client, principal, str(project_id), "Requirement"
    )
    profiles = await _fetch_nodes(
        knowledge_client, principal, str(project_id), "ModuleProfile"
    )
    async with session_factory() as session:
        all_sources = list(
            (
                await session.execute(
                    select(ProjectSource).where(ProjectSource.project_id == project_id)
                )
            )
            .scalars()
            .all()
        )
        active_source_ids = [src.id for src in all_sources if src.is_active]
        module_stmt = select(CodeModule).where(
            CodeModule.project_id == project_id,
            CodeModule.is_stale.is_(False),
        )
        if all_sources:
            module_stmt = module_stmt.where(CodeModule.source_id.in_(active_source_ids))
        modules = list((await session.execute(module_stmt)).scalars().all())
        module_dicts = [
            {
                "id": str(m.id),
                "file_path": m.file_path,
                "qualified_name": m.qualified_name,
                "short_name": m.short_name,
                "module_type": m.module_type,
                "line_start": m.line_start,
                "line_end": m.line_end,
                "signature": m.signature,
                "docstring": m.docstring,
                "content_hash": m.content_hash,
            }
            for m in modules
        ]
        links = build_requirement_links(requirements, module_dicts, profiles)
        module_by_id = {item["id"]: item for item in module_dicts}
        candidate_items, candidate_count = _build_rule_candidate_items(
            project_id, links, module_by_id, cap=20
        )
        task = await _lock_task(session, task_id)
        if _lease_state(task, lease_owner) is not None:
            await session.rollback()
            raise _LeaseAbortedError("cognition build lease lost before link commit")
        await session.commit()

    warnings = [] if requirements else ["项目暂无 Requirement 知识节点，关联为空"]
    submitted = 0
    submit_status = "skipped"
    if candidate_items and hasattr(knowledge_client, "submit"):
        digest = hashlib.sha256(
            "|".join(sorted(str(item.get("key") or "") for item in candidate_items if item.get("key")))
            .encode("utf-8")
        ).hexdigest()[:16]
        payload_items = [
            {k: v for k, v in item.items() if k != "key"} for item in candidate_items
        ]
        try:
            result = await knowledge_client.submit(
                principal,
                project_id=str(project_id),
                operation_id=f"cognition-rule-candidates-{project_id}-{digest}",
                items=payload_items,
                batch_type="submit_knowledge",
            )
            submitted = len(payload_items)
            submit_status = str(result.get("status") or "submitted")
        except Exception as exc:  # noqa: BLE001 - 候选提审失败不影响构建步骤完成
            logger.warning("规则关联候选提审失败: %s", exc)
            warnings.append(f"rule_candidate_submit_failed: {type(exc).__name__}")
            submit_status = "failed"
    return (
        {
            "requirements": len(requirements),
            "module_profiles": len(profiles),
            "code_modules": len(modules),
            "candidates": candidate_count,
            "submitted_items": submitted,
            "submit_status": submit_status,
        },
        warnings,
        len(requirements),
        len(requirements),
    )


def _build_rule_candidate_items(
    project_id: uuid.UUID,
    links: list[dict[str, Any]],
    module_by_id: dict[str, dict[str, Any]],
    *,
    cap: int = 20,
) -> tuple[list[dict[str, Any]], int]:
    """把规则候选转为待审批 CodeSnippet 节点 + 需求关系边（不直接写有效链接）。"""
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    count = 0
    for link in links:
        if count >= cap:
            break
        req_id = str(link.get("requirement_node_id") or "")
        module_id = str(link.get("code_module_id") or "")
        module = module_by_id.get(module_id)
        if not req_id or module is None:
            continue
        dedupe_key = (req_id, module_id)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        count += 1
        ref = f"cand-{count}"
        module_type = str(module.get("module_type") or "module")
        snippet_type = "function" if module_type == "method" else module_type
        if snippet_type not in {"class", "function", "module"}:
            snippet_type = "module"
        responsibility = (
            str(module.get("docstring") or "").strip()
            or f"{module.get('qualified_name') or module.get('short_name')} @ {module.get('file_path')}:"
            f"{module.get('line_start')}-{module.get('line_end') or module.get('line_start')}"
        )
        code_ref: dict[str, Any] = {
            "code_module_id": module_id,
            "file_path": module.get("file_path"),
            "line_start": module.get("line_start"),
            "line_end": module.get("line_end"),
        }
        if module.get("content_hash"):
            code_ref["content_hash"] = module.get("content_hash")
        properties: dict[str, Any] = {
            "name": module.get("short_name") or module.get("qualified_name"),
            "type": snippet_type,
            "responsibility": responsibility[:500],
            "file_path": module.get("file_path"),
        }
        if module.get("signature"):
            properties["signature"] = str(module.get("signature"))[:2000]
        items.append(
            {
                "key": f"{req_id}:{module_id}",
                "item_type": "node",
                "action": "create",
                "entity_type": "CodeSnippet",
                "ref": ref,
                "payload": {
                    "title": f"{module.get('short_name') or module_id} ({module.get('file_path')})"[:200],
                    "content": responsibility[:2000],
                    "properties": properties,
                    "source": {
                        "origin": "cognition_build_rule",
                        "project_id": str(project_id),
                        "code_ref": code_ref,
                        "rule_candidate": {
                            "requirement_node_id": req_id,
                            "requirement_key": link.get("requirement_key"),
                            "link_type": link.get("link_type"),
                            "confidence": link.get("confidence"),
                            "evidence": link.get("evidence"),
                        },
                    },
                },
            }
        )
        items.append(
            {
                "item_type": "edge",
                "action": "create",
                "entity_type": "relates_to",
                "payload": {
                    "from_ref": ref,
                    "to_ref": req_id,
                    "properties": {
                        "relation_basis": "rule_candidate_requires_review",
                        "link_type": link.get("link_type"),
                        "confidence": link.get("confidence"),
                        "evidence": link.get("evidence"),
                        "rule_version": link.get("rule_version"),
                    },
                },
            }
        )
    return items, count


async def _step_recompute_governance(
    project_id: uuid.UUID,
    *,
    knowledge_client: Any,
) -> tuple[dict[str, Any], list[str], int, int]:
    from reqradar.infrastructure.knowledge import build_service_principal

    principal = build_service_principal(
        actor_id="system:cognition-build",
        project_id=project_id,
        caller_service=knowledge_client.service_id,
    )
    stats = await knowledge_client.recompute_governance(
        principal, str(project_id), dry_run=False, limit=500
    )
    changed = int(stats.get("changed") or 0)
    checked = int(stats.get("checked") or 0)
    return (
        {
            "checked": checked,
            "changed": changed,
        },
        [],
        checked,
        checked,
    )


async def _step_audit(
    project_id: uuid.UUID,
    *,
    session_factory: Any,
) -> tuple[dict[str, Any], list[str], int, int]:
    async with session_factory() as session:
        counts = {
            "code_modules": int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(CodeModule)
                        .where(
                            CodeModule.project_id == project_id,
                            CodeModule.is_stale.is_(False),
                        )
                    )
                ).scalar_one()
                or 0
            ),
            "code_dependencies": int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(CodeDependency)
                        .where(
                            CodeDependency.project_id == project_id,
                            CodeDependency.is_stale.is_(False),
                        )
                    )
                ).scalar_one()
                or 0
            ),
            "requirement_code_links": int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(RequirementCodeLink)
                        .where(
                            RequirementCodeLink.project_id == project_id,
                            RequirementCodeLink.is_stale.is_(False),
                        )
                    )
                ).scalar_one()
                or 0
            ),
            "git_commits": int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(GitCommit)
                        .where(
                            GitCommit.project_id == project_id,
                            GitCommit.is_stale.is_(False),
                        )
                    )
                ).scalar_one()
                or 0
            ),
        }
    return counts, [], 0, 0


async def _release_task_lease(
    session_factory: Any, tid: uuid.UUID, lease_owner: str
) -> None:
    try:
        async with session_factory() as session:
            task = await _lock_task(session, tid)
            if task is not None and task.status == "running" and task.lease_owner == lease_owner:
                task.status = "pending"
                task.lease_owner = None
                task.lease_expires_at = None
                task.current_step = None
                task.updated_at = datetime.now(UTC)
                await session.execute(
                    update(CognitionBuildStep)
                    .where(
                        CognitionBuildStep.task_id == tid,
                        CognitionBuildStep.status == "running",
                    )
                    .values(status="pending")
                )
                await session.commit()
            else:
                await session.rollback()
    except Exception as exc:  # noqa: BLE001
        logger.warning("cognition build cancel release lease failed: %s", exc)


async def execute_build_task(
    task_id: str | uuid.UUID,
    *,
    session_factory: Any,
    vectorizer: Any,
    is_postgres: bool,
    knowledge_client: Any | None = None,
) -> dict[str, Any]:
    """执行单个构建任务（供 worker 与测试直接调用）。"""
    from reqradar.infrastructure.knowledge import (
        KnowledgeServiceClient,
        build_service_principal,
    )

    tid = uuid.UUID(str(task_id))
    lease_owner = _worker_id()
    try:
        async with session_factory() as session:
            task = await session.get(CognitionBuildTask, tid)
            if task is None:
                raise ValueError(f"认知构建任务不存在: {task_id}")
            if task.status == "cancelled":
                return {"task_id": str(tid), "status": "cancelled"}
            now = datetime.now(UTC)
            if task.status == "running":
                if task.lease_owner not in (None, lease_owner) and (
                    task.lease_expires_at is not None and task.lease_expires_at > now
                ):
                    return {"task_id": str(tid), "status": "lost_lease"}
            task.status = "running"
            task.error = None
            task.lease_owner = lease_owner
            task.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
            if task.started_at is None:
                task.started_at = now
            task.updated_at = now
            project_id = task.project_id
            actor = task.actor or "system:cognition-build"
            options = dict(task.options or {})
            await session.commit()
    except asyncio.CancelledError:
        await asyncio.shield(_release_task_lease(session_factory, tid, lease_owner))
        raise

    client = knowledge_client or KnowledgeServiceClient(service_id="ingestion-service")
    own_client = knowledge_client is None
    aggregated: dict[str, Any] = {}
    project_uuid = project_id
    try:
        async with session_factory() as session:
            steps = list(
                (
                    await session.execute(
                        select(CognitionBuildStep)
                        .where(CognitionBuildStep.task_id == tid)
                        .order_by(CognitionBuildStep.step_order.asc())
                    )
                )
                .scalars()
                .all()
            )
            step_keys = [s.step_key for s in steps]
        handlers = {
            "index_code": lambda: _step_index_code(
                project_uuid,
                session_factory=session_factory,
                vectorizer=vectorizer,
                is_postgres=is_postgres,
                options=options,
            ),
            "ingest_git": lambda: _step_ingest_git(
                project_uuid, session_factory=session_factory, options=options
            ),
            "build_requirement_code_links": lambda: _step_build_links(
                project_uuid,
                session_factory=session_factory,
                knowledge_client=client,
                task_id=tid,
                lease_owner=lease_owner,
            ),
            "recompute_governance": lambda: _step_recompute_governance(
                project_uuid, knowledge_client=client
            ),
            "audit": lambda: _step_audit(
                project_uuid,
                session_factory=session_factory,
            ),
        }
        for step_key in step_keys:
            async with session_factory() as session:
                task = await _lock_task(session, tid)
                state = _lease_state(task, lease_owner)
                if state is not None:
                    await session.rollback()
                    return {"task_id": str(tid), "status": state}
                assert task is not None
                task.current_step = step_key
                task.lease_expires_at = datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS)
                task.updated_at = datetime.now(UTC)
                await touch_task_step(
                    session,
                    task_id=tid,
                    step_key=step_key,
                    status="running",
                    increment_attempt=True,
                )
                await session.commit()
            try:
                handler = handlers.get(step_key)
                if handler is None:
                    raise ValueError(f"未知构建步骤: {step_key}")
                step_result, abort_reason = await _run_handler_with_heartbeat(
                    handler,
                    task_id=tid,
                    lease_owner=lease_owner,
                    session_factory=session_factory,
                )
                if abort_reason is not None:
                    if abort_reason == "cancelled":
                        actual_status = "cancelled"
                        async with session_factory() as session:
                            task = await _lock_task(session, tid)
                            if (
                                task is not None
                                and task.status == "cancelled"
                                and task.lease_owner in (None, lease_owner)
                            ):
                                await touch_task_step(
                                    session,
                                    task_id=tid,
                                    step_key=step_key,
                                    status="cancelled",
                                )
                                task.current_step = None
                                if task.lease_owner == lease_owner:
                                    task.lease_owner = None
                                    task.lease_expires_at = None
                                if task.finished_at is None:
                                    task.finished_at = datetime.now(UTC)
                                task.updated_at = datetime.now(UTC)
                                await session.commit()
                            else:
                                actual_status = (
                                    "cancelled"
                                    if task is not None and task.status == "cancelled"
                                    else "lost_lease"
                                )
                                await session.rollback()
                        return {"task_id": str(tid), "status": actual_status}
                    return {"task_id": str(tid), "status": "lost_lease"}
                assert step_result is not None
                stats, warnings, total, processed = step_result
                async with session_factory() as session:
                    task = await _lock_task(session, tid)
                    state = _lease_state(task, lease_owner)
                    if state is not None:
                        await session.rollback()
                        return {"task_id": str(tid), "status": state}
                    assert task is not None
                    await touch_task_step(
                        session,
                        task_id=tid,
                        step_key=step_key,
                        status="succeeded",
                        stats=stats,
                        warnings=warnings,
                        total=total,
                        processed=processed,
                    )
                    merged_warnings = list(dict.fromkeys([*list(task.warnings or []), *warnings]))
                    task.warnings = merged_warnings[:50]
                    task.lease_expires_at = datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS)
                    task.updated_at = datetime.now(UTC)
                    if step_key == "index_code":
                        source_commits = {
                            str(entry.get("source_key")): entry.get("commit")
                            for entry in (stats.get("sources") or [])
                            if isinstance(entry, dict) and entry.get("source_key")
                        }
                        if source_commits:
                            source_rows = list(
                                (
                                    await session.execute(
                                        select(ProjectSource).where(
                                            ProjectSource.project_id == project_uuid,
                                            ProjectSource.source_key.in_(list(source_commits)),
                                        )
                                    )
                                )
                                .scalars()
                                .all()
                            )
                            indexed_at = datetime.now(UTC)
                            for source_row in source_rows:
                                commit_value = source_commits.get(source_row.source_key)
                                if commit_value:
                                    source_row.last_indexed_commit = commit_value
                                    source_row.last_indexed_at = indexed_at
                    await session.commit()
                aggregated[step_key] = stats
            except _LeaseAbortedError as exc:
                logger.info(
                    "cognition build step aborted by lease loss: task=%s step=%s error=%s",
                    tid,
                    step_key,
                    exc,
                )
                async with session_factory() as session:
                    task = await _lock_task(session, tid)
                    state = _lease_state(task, lease_owner)
                    await session.rollback()
                return {"task_id": str(tid), "status": state or "lost_lease"}
            except Exception as exc:  # noqa: BLE001 - 步骤失败写入任务记录
                err = f"{type(exc).__name__}: {str(exc)[:1000]}"
                logger.exception("cognition build step failed: task=%s step=%s", tid, step_key)
                async with session_factory() as session:
                    task = await _lock_task(session, tid)
                    state = _lease_state(task, lease_owner)
                    if state is not None:
                        await session.rollback()
                        return {"task_id": str(tid), "status": state}
                    assert task is not None
                    await touch_task_step(
                        session,
                        task_id=tid,
                        step_key=step_key,
                        status="failed",
                        error=err,
                    )
                    task.status = "failed"
                    task.error = err
                    task.current_step = step_key
                    task.finished_at = datetime.now(UTC)
                    task.lease_owner = None
                    task.lease_expires_at = None
                    task.stats = aggregated
                    task.updated_at = datetime.now(UTC)
                    project = await session.get(Project, project_uuid)
                    if project is not None:
                        meta = dict(project.index_metadata or {})
                        meta.update(
                            {
                                "status": "failed",
                                "errors": [err],
                                "attempted_at": datetime.now(UTC).isoformat(),
                            }
                        )
                        project.status = "failed"
                        project.index_metadata = meta
                    await write_operation_audit(
                        session,
                        project_id=project_uuid,
                        actor=actor,
                        action="cognition_build_failed",
                        target_type="cognition_build_task",
                        target_id=str(tid),
                        task_id=tid,
                        detail={"step": step_key, "error": err},
                    )
                    await session.commit()
                return {"task_id": str(tid), "status": "failed", "error": err}
        source_revisions: dict[str, str] = {}
        async with session_factory() as session:
            task = await _lock_task(session, tid)
            state = _lease_state(task, lease_owner)
            if state is not None:
                await session.rollback()
                return {"task_id": str(tid), "status": state}
            assert task is not None
            project = await session.get(Project, project_uuid)
            all_source_rows = list(
                (
                    await session.execute(
                        select(ProjectSource).where(ProjectSource.project_id == project_uuid)
                    )
                )
                .scalars()
                .all()
            )
            source_rows = [src for src in all_source_rows if src.is_active]
            inactive_source_ids = [src.id for src in all_source_rows if not src.is_active]
            if all_source_rows:
                stale_source_condition = CodeModule.source_id.is_(None)
                if inactive_source_ids:
                    stale_source_condition = stale_source_condition | CodeModule.source_id.in_(
                        inactive_source_ids
                    )
                stale_module_ids = list(
                    (
                        await session.execute(
                            select(CodeModule.id).where(
                                CodeModule.project_id == project_uuid,
                                CodeModule.is_stale.is_(False),
                                stale_source_condition,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                if stale_module_ids:
                    await session.execute(
                        update(RequirementCodeLink)
                        .where(RequirementCodeLink.code_module_id.in_(stale_module_ids))
                        .values(is_stale=True)
                    )
                    await session.execute(
                        update(CodeDependency)
                        .where(
                            or_(
                                CodeDependency.source_module_id.in_(stale_module_ids),
                                CodeDependency.target_module_id.in_(stale_module_ids),
                            )
                        )
                        .values(is_stale=True)
                    )
                await session.execute(
                    update(CodeModule)
                    .where(
                        CodeModule.project_id == project_uuid,
                        CodeModule.is_stale.is_(False),
                        stale_source_condition,
                    )
                    .values(is_stale=True, updated_at=datetime.now(UTC))
                )
                git_stale_condition = GitCommit.source_id.is_(None)
                if inactive_source_ids:
                    git_stale_condition = git_stale_condition | GitCommit.source_id.in_(
                        inactive_source_ids
                    )
                await session.execute(
                    update(GitCommit)
                    .where(
                        GitCommit.project_id == project_uuid,
                        GitCommit.is_stale.is_(False),
                        git_stale_condition,
                    )
                    .values(is_stale=True)
                )
            source_revisions = {
                f"repo:{project_uuid}:{src.source_key}": str(
                    src.last_indexed_commit or src.pinned_commit
                )
                for src in source_rows
                if (src.last_indexed_commit or src.pinned_commit)
            }
            combined = hashlib.sha256(
                json.dumps(source_revisions, sort_keys=True).encode("utf-8")
            ).hexdigest()[:64]
            now_done = datetime.now(UTC)
            failed_sources = int(
                (aggregated.get("index_code") or {}).get("failed_sources") or 0
            ) + int((aggregated.get("ingest_git") or {}).get("failed_sources") or 0)
            partial = failed_sources > 0
            if project is not None:
                project.indexed_at = now_done
                project.indexed_revision = combined
                project.status = "stale" if partial else "ready"
                project.index_metadata = {
                    "status": "partial" if partial else "ready",
                    "revision": combined,
                    "source_revisions": source_revisions,
                    "failed_sources": failed_sources,
                    "errors": list(task.warnings or [])[:20] if partial else [],
                    "attempted_at": now_done.isoformat(),
                }
            task.status = "succeeded"
            task.current_step = None
            task.finished_at = now_done
            task.stats = aggregated
            task.warnings = list(task.warnings or [])
            task.lease_owner = None
            task.lease_expires_at = None
            task.updated_at = now_done
            await write_operation_audit(
                session,
                project_id=project_uuid,
                actor=actor,
                action="cognition_build_completed",
                target_type="cognition_build_task",
                target_id=str(tid),
                task_id=tid,
                detail={"counts": aggregated.get("audit") or {}, "steps": aggregated},
            )
            await session.commit()
        if source_revisions:
            principal = build_service_principal(
                actor_id="system:cognition-build",
                project_id=project_uuid,
                caller_service=client.service_id,
            )
            try:
                await client.create_watermark(
                    principal,
                    str(project_uuid),
                    label=f"cognition_build:{combined[:16]}",
                    source_revisions=source_revisions,
                    indexed_revision=combined,
                )
            except Exception as wm_exc:  # noqa: BLE001 - 水位失败不阻断任务完成
                logger.warning("cognition build create watermark failed: %s", wm_exc)
            try:
                await client.reconcile_freshness(
                    principal, str(project_uuid), source_revisions
                )
            except Exception as exc:  # noqa: BLE001 - freshness 同步失败不阻断任务完成
                logger.warning("cognition build reconcile freshness failed: %s", exc)
        return {"task_id": str(tid), "status": "succeeded", "stats": aggregated}
    except asyncio.CancelledError:
        # worker 关闭/外层取消时释放租约，避免重启后等待 1 小时租约过期。
        await asyncio.shield(_release_task_lease(session_factory, tid, lease_owner))
        raise
    finally:
        if own_client:
            await client.close()


async def worker_loop(
    *,
    session_factory: Any,
    vectorizer: Any,
    is_postgres: bool,
    stop_event: asyncio.Event,
    poll_interval: float = 2.0,
) -> None:
    """常驻轮询构建任务队列；服务关闭时通过 stop_event 退出。"""
    while not stop_event.is_set():
        try:
            task_id = await claim_next_task(session_factory)
            if task_id:
                await execute_build_task(
                    task_id,
                    session_factory=session_factory,
                    vectorizer=vectorizer,
                    is_postgres=is_postgres,
                )
                continue
        except Exception as exc:  # noqa: BLE001 - worker 不因单次异常退出
            logger.warning("cognition build worker loop error: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_interval)
        except TimeoutError:
            pass
