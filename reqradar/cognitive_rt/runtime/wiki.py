"""Runtime Wiki 服务 — Session 级运行时工作记忆。

设计基线：`docs/07_RUNTIME_WIKI_DESIGN.md`（P3）。

- 表位于 ReqRadar public schema（runtime_wikis / runtime_wiki_entries /
  runtime_wiki_revisions），与长期知识 knowledge schema 分表分生命周期；
- 每次条目/文档写入 revision += 1 并保存 revision 快照；
- Session 完成后冻结（frozen_at），冻结后默认拒绝写入（WikiFrozenError）；
- Checkpoint 记录 wiki_revision；恢复时按 revision 对齐：
  C == R 复用；C > R 回滚到快照 R；C < R fail-fast（WikiRevisionMismatchError）；
- 只允许当前 Session/项目读写，跨 Session/项目拒绝（WikiAccessError）。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.kernel.models import (
    CognitiveSession,
    RuntimeWiki,
    RuntimeWikiEntry,
    RuntimeWikiRevision,
)

logger = logging.getLogger("reqradar.cognitive_rt.runtime.wiki")


class WikiError(Exception):
    """Runtime Wiki 基础错误。"""

    code = "WIKI_ERROR"
    status_code = 400

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code


class WikiNotFoundError(WikiError, LookupError):
    code = "WIKI_NOT_FOUND"
    status_code = 404


class WikiFrozenError(WikiError):
    code = "WIKI_FROZEN"
    status_code = 409


class WikiRevisionMismatchError(WikiError):
    code = "WIKI_REVISION_MISMATCH"
    status_code = 409


class WikiRevisionConflictError(WikiError):
    code = "WIKI_REVISION_CONFLICT"
    status_code = 409


class WikiAccessError(WikiError):
    code = "WIKI_ACCESS_DENIED"
    status_code = 403


class WikiValidationError(WikiError):
    code = "WIKI_INVALID_INPUT"
    status_code = 400


def _to_uuid(value: str | UUID, *, label: str = "id") -> UUID:
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise WikiValidationError(f"非法 {label}: {value!r}") from exc


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


VALID_MEMORY_TYPES = frozenset({"FACT", "DECISION", "FINDING", "ASSUMPTION", "EXPERIENCE"})
VALID_WIKI_STATUSES = frozenset({"ACTIVE", "SUPERSEDED", "CONFLICTED", "ARCHIVED"})


def _is_archived(status: Any) -> bool:
    return str(status or "").lower() in ("archived", "archive")


def _normalize_status(status: Any, default: str = "ACTIVE") -> str:
    value = str(status or default).strip()
    if not value:
        value = default
    upper = value.upper()
    if upper in VALID_WIKI_STATUSES:
        return upper
    raise WikiValidationError(f"非法 Wiki 状态: {status}")


def entry_to_dict(entry: RuntimeWikiEntry) -> dict[str, Any]:
    memory_type = str(getattr(entry, "memory_type", None) or "FACT")
    status_value = str(entry.status or "ACTIVE")
    if status_value.lower() in ("active", "archived", "superseded", "conflicted"):
        status_value = status_value.upper()
    data = {
        "id": str(entry.id),
        "wiki_id": str(entry.wiki_id),
        "section": entry.section,
        "key": entry.key,
        "content": entry.content,
        "tags": list(entry.tags or []),
        "source_refs": list(entry.source_refs or []),
        "confidence": float(entry.confidence or 0.0),
        "status": status_value,
        "memory_type": memory_type,
        "expires_at": _iso(getattr(entry, "expires_at", None)),
        "supersedes": getattr(entry, "supersedes", None),
        "conflicts_with": list(getattr(entry, "conflicts_with", None) or []),
        "schema_version": str(getattr(entry, "schema_version", None) or "v1"),
        "source_session_id": getattr(entry, "source_session_id", None),
        "source_run_id": getattr(entry, "source_run_id", None),
        "created_by": getattr(entry, "created_by", None),
        "unverified": memory_type == "ASSUMPTION" and status_value == "ACTIVE",
        "created_at": _iso(entry.created_at),
        "updated_at": _iso(entry.updated_at),
    }
    return data


def _entry_snapshot(entry: RuntimeWikiEntry) -> dict[str, Any]:
    data = entry_to_dict(entry)
    # 快照保留 id，便于恢复后条目 id 稳定（提炼幂等键不受恢复影响）
    return data


def _build_content(
    entries: list[RuntimeWikiEntry],
    previous_content: dict[str, Any] | None = None,
    *,
    preserve_extra: bool = True,
) -> dict[str, Any]:
    """由条目重建 sections，同时保留整文档模式写入的非 sections 顶层字段。"""
    sections: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if _is_archived(entry.status):
            continue
        sections.setdefault(entry.section, {})[entry.key] = {
            "content": entry.content,
            "tags": list(entry.tags or []),
            "source_refs": list(entry.source_refs or []),
            "confidence": float(entry.confidence or 0.0),
            "memory_type": str(getattr(entry, "memory_type", None) or "FACT"),
            "status": str(entry.status or "ACTIVE"),
            "supersedes": getattr(entry, "supersedes", None),
            "conflicts_with": list(getattr(entry, "conflicts_with", None) or []),
            "expires_at": _iso(getattr(entry, "expires_at", None)),
            "schema_version": str(getattr(entry, "schema_version", None) or "v1"),
        }
    content: dict[str, Any] = {}
    if preserve_extra and isinstance(previous_content, dict):
        content.update({k: v for k, v in previous_content.items() if k != "sections"})
    content["sections"] = sections
    return content


def wiki_to_dict(
    wiki: RuntimeWiki,
    entries: list[RuntimeWikiEntry] | None = None,
    *,
    include_entries: bool = True,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": str(wiki.id),
        "session_id": str(wiki.session_id),
        "project_id": str(wiki.project_id),
        "revision": int(wiki.revision or 0),
        "content": dict(wiki.content or {}),
        "frozen": wiki.frozen_at is not None,
        "frozen_at": _iso(wiki.frozen_at),
        "created_at": _iso(wiki.created_at),
        "updated_at": _iso(wiki.updated_at),
    }
    if include_entries:
        data["entries"] = [entry_to_dict(e) for e in (entries or [])]
    return data


class RuntimeWikiService:
    """Runtime Wiki 持久化与生命周期服务（PG/SQLite 异步会话）。"""

    def __init__(self, db_session_factory: Any | None = None) -> None:
        self._db_session_factory = db_session_factory

    def set_db_session_factory(self, factory: Any | None) -> None:
        self._db_session_factory = factory

    def _session(self) -> AsyncSession:
        if self._db_session_factory is None:
            raise RuntimeError("RuntimeWikiService 未注入 db_session_factory")
        return self._db_session_factory()

    # ── 公开查询 API ────────────────────────────────────────────

    async def ensure_wiki(self, session_id: str | UUID, project_id: str | UUID) -> dict[str, Any]:
        """确保当前 Session 的 Wiki 存在（revision=0 空文档）。"""
        session_uuid = _to_uuid(session_id, label="session_id")
        project_uuid = _to_uuid(project_id, label="project_id")
        async with self._session() as session:
            wiki = await self._get_wiki_orm(session, session_uuid)
            if wiki is not None:
                if wiki.project_id != project_uuid:
                    raise WikiAccessError("Wiki 不属于当前项目")
                entries = await self._load_entries(session, wiki.id)
                return wiki_to_dict(wiki, entries)
            await self._check_session_project(session, session_uuid, project_uuid)
            now = datetime.now(UTC)
            wiki = RuntimeWiki(
                id=uuid4(),
                session_id=session_uuid,
                project_id=project_uuid,
                revision=0,
                content={},
                created_at=now,
                updated_at=now,
            )
            session.add(wiki)
            await session.flush()
            session.add(
                RuntimeWikiRevision(
                    id=uuid4(),
                    wiki_id=wiki.id,
                    revision=0,
                    snapshot={"content": {}, "entries": []},
                    created_at=now,
                )
            )
            await session.commit()
            return wiki_to_dict(wiki, [])

    async def get_wiki(
        self,
        session_id: str | UUID,
        *,
        project_id: str | UUID | None = None,
        include_entries: bool = True,
    ) -> dict[str, Any]:
        session_uuid = _to_uuid(session_id, label="session_id")
        async with self._session() as session:
            wiki = await self._get_wiki_orm(session, session_uuid)
            if wiki is None:
                raise WikiNotFoundError(f"Session {session_id} 的 Runtime Wiki 不存在")
            self._check_project(wiki, project_id)
            entries = await self._load_entries(session, wiki.id)
            return wiki_to_dict(wiki, entries, include_entries=include_entries)

    async def get_entry(
        self,
        entry_id: str | UUID,
        *,
        session_id: str | UUID,
        project_id: str | UUID | None = None,
    ) -> dict[str, Any]:
        entry_uuid = _to_uuid(entry_id, label="entry_id")
        session_uuid = _to_uuid(session_id, label="session_id")
        async with self._session() as session:
            wiki = await self._get_wiki_orm(session, session_uuid)
            if wiki is None:
                raise WikiNotFoundError("Runtime Wiki 不存在")
            self._check_project(wiki, project_id)
            entry = (
                await session.execute(
                    select(RuntimeWikiEntry).where(
                        RuntimeWikiEntry.id == entry_uuid,
                        RuntimeWikiEntry.wiki_id == wiki.id,
                    )
                )
            ).scalar_one_or_none()
            if entry is None:
                raise WikiNotFoundError(f"Wiki 条目不存在: {entry_id}")
            return entry_to_dict(entry)

    async def list_revisions(
        self,
        session_id: str | UUID,
        *,
        project_id: str | UUID | None = None,
    ) -> list[dict[str, Any]]:
        session_uuid = _to_uuid(session_id, label="session_id")
        async with self._session() as session:
            wiki = await self._get_wiki_orm(session, session_uuid)
            if wiki is None:
                raise WikiNotFoundError("Runtime Wiki 不存在")
            self._check_project(wiki, project_id)
            rows = (
                (
                    await session.execute(
                        select(RuntimeWikiRevision)
                        .where(RuntimeWikiRevision.wiki_id == wiki.id)
                        .order_by(RuntimeWikiRevision.revision.desc())
                    )
                )
                .scalars()
                .all()
            )
            return [
                {
                    "id": str(row.id),
                    "wiki_id": str(row.wiki_id),
                    "revision": row.revision,
                    "snapshot": row.snapshot or {},
                    "created_at": _iso(row.created_at),
                }
                for row in rows
            ]

    async def get_revision_snapshot(
        self,
        session_id: str | UUID,
        revision: int,
        *,
        project_id: str | UUID | None = None,
    ) -> dict[str, Any]:
        session_uuid = _to_uuid(session_id, label="session_id")
        async with self._session() as session:
            wiki = await self._get_wiki_orm(session, session_uuid)
            if wiki is None:
                raise WikiNotFoundError("Runtime Wiki 不存在")
            self._check_project(wiki, project_id)
            row = await self._get_revision_orm(session, wiki.id, int(revision))
            if row is None:
                raise WikiNotFoundError(f"Wiki revision {revision} 不存在")
            return {
                "wiki_id": str(wiki.id),
                "revision": row.revision,
                "snapshot": row.snapshot or {},
                "created_at": _iso(row.created_at),
            }

    # ── 写入 API ────────────────────────────────────────────────

    async def upsert_entry(
        self,
        session_id: str | UUID,
        project_id: str | UUID,
        *,
        section: str,
        key: str,
        content: str,
        tags: list[str] | None = None,
        source_refs: list[Any] | None = None,
        confidence: float | None = None,
        expected_revision: int | None = None,
        actor: str = "cognitive-rt",
        memory_type: str = "FACT",
        status: str = "ACTIVE",
        expires_at: datetime | None = None,
        supersedes: str | None = None,
        conflicts_with: list[str] | None = None,
        schema_version: str = "v1",
        source_session_id: str | None = None,
        source_run_id: str | None = None,
        created_by: str | None = None,
    ) -> dict[str, Any]:
        """新增/更新 Wiki 条目，revision += 1 并保存快照。"""
        section = str(section or "").strip()
        key = str(key or "").strip()
        if not section or not key:
            raise WikiValidationError("section 与 key 必填")
        if content is None:
            raise WikiValidationError("content 必填")
        confidence_value = 0.5 if confidence is None else float(confidence)
        if not 0.0 <= confidence_value <= 1.0:
            raise WikiValidationError("confidence 必须在 0~1 范围内")
        memory_type_value = str(memory_type or "FACT").upper()
        if memory_type_value not in VALID_MEMORY_TYPES:
            raise WikiValidationError(f"非法 memory_type: {memory_type}")
        status_value = _normalize_status(status, "ACTIVE")
        if expires_at is not None and isinstance(expires_at, str):
            try:
                expires_at = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            except ValueError as exc:
                raise WikiValidationError("expires_at 格式非法") from exc
        now_ts = datetime.now(UTC)

        session_uuid = _to_uuid(session_id, label="session_id")
        project_uuid = _to_uuid(project_id, label="project_id")
        async with self._session() as session:
            wiki = await self._ensure_wiki_in_session(
                session, session_uuid, project_uuid, for_update=True
            )
            if wiki.frozen_at is not None:
                raise WikiFrozenError("Runtime Wiki 已冻结，拒绝写入")
            if expected_revision is not None and int(wiki.revision) != int(expected_revision):
                raise WikiRevisionConflictError(
                    f"Wiki revision 冲突: 期望 {expected_revision}，当前 {wiki.revision}"
                )
            existing = (
                await session.execute(
                    select(RuntimeWikiEntry).where(
                        RuntimeWikiEntry.wiki_id == wiki.id,
                        RuntimeWikiEntry.section == section,
                        RuntimeWikiEntry.key == key,
                    )
                )
            ).scalar_one_or_none()
            now = datetime.now(UTC)
            if existing is None:
                existing = RuntimeWikiEntry(
                    id=uuid4(),
                    wiki_id=wiki.id,
                    section=section,
                    key=key,
                    content=str(content),
                    tags=list(tags or []),
                    source_refs=list(source_refs or []),
                    confidence=confidence_value,
                    status=status_value,
                    memory_type=memory_type_value,
                    expires_at=expires_at,
                    supersedes=supersedes,
                    conflicts_with=list(conflicts_with or []),
                    schema_version=schema_version,
                    source_session_id=source_session_id or str(session_uuid),
                    source_run_id=source_run_id,
                    created_by=created_by or actor,
                    created_at=now,
                    updated_at=now,
                )
                session.add(existing)
            else:
                existing.content = str(content)
                existing.tags = list(tags if tags is not None else (existing.tags or []))
                existing.source_refs = list(
                    source_refs if source_refs is not None else (existing.source_refs or [])
                )
                existing.confidence = confidence_value
                existing.status = status_value
                existing.memory_type = memory_type_value
                existing.expires_at = expires_at if expires_at is not None else getattr(existing, "expires_at", None)
                existing.supersedes = supersedes if supersedes is not None else getattr(existing, "supersedes", None)
                existing.conflicts_with = list(conflicts_with if conflicts_with is not None else (getattr(existing, "conflicts_with", None) or []))
                existing.schema_version = schema_version
                existing.source_session_id = source_session_id or str(session_uuid)
                existing.source_run_id = source_run_id or getattr(existing, "source_run_id", None)
                existing.created_by = created_by or actor
                existing.updated_at = now
            await session.flush()
            result_wiki, entries = await self._bump_revision(
                session, wiki, now=now, content_override=None
            )
            await session.commit()
            return wiki_to_dict(result_wiki, entries)

    async def write_document(
        self,
        session_id: str | UUID,
        project_id: str | UUID,
        *,
        content: dict[str, Any],
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        """整文档写入 content 快照，revision += 1；sections 结构同步到条目表保持双模式一致。"""
        if not isinstance(content, dict):
            raise WikiValidationError("content 必须为对象")
        session_uuid = _to_uuid(session_id, label="session_id")
        project_uuid = _to_uuid(project_id, label="project_id")
        async with self._session() as session:
            wiki = await self._ensure_wiki_in_session(
                session, session_uuid, project_uuid, for_update=True
            )
            if wiki.frozen_at is not None:
                raise WikiFrozenError("Runtime Wiki 已冻结，拒绝写入")
            if expected_revision is not None and int(wiki.revision) != int(expected_revision):
                raise WikiRevisionConflictError(
                    f"Wiki revision 冲突: 期望 {expected_revision}，当前 {wiki.revision}"
                )
            now = datetime.now(UTC)
            content_copy = dict(content)
            if isinstance(content_copy.get("sections"), dict):
                await self._sync_entries_from_content(session, wiki, content_copy, now=now)
                await session.flush()
            result_wiki, entries = await self._bump_revision(
                session, wiki, now=now, content_override=content_copy
            )
            await session.commit()
            return wiki_to_dict(result_wiki, entries)

    async def archive_entry(
        self,
        entry_id: str | UUID,
        *,
        session_id: str | UUID,
        project_id: str | UUID | None = None,
    ) -> dict[str, Any]:
        entry_uuid = _to_uuid(entry_id, label="entry_id")
        session_uuid = _to_uuid(session_id, label="session_id")
        async with self._session() as session:
            wiki = await self._get_wiki_orm(session, session_uuid, for_update=True)
            if wiki is None:
                raise WikiNotFoundError("Runtime Wiki 不存在")
            self._check_project(wiki, project_id)
            if wiki.frozen_at is not None:
                raise WikiFrozenError("Runtime Wiki 已冻结，拒绝写入")
            entry = (
                await session.execute(
                    select(RuntimeWikiEntry).where(
                        RuntimeWikiEntry.id == entry_uuid,
                        RuntimeWikiEntry.wiki_id == wiki.id,
                    )
                )
            ).scalar_one_or_none()
            if entry is None:
                raise WikiNotFoundError(f"Wiki 条目不存在: {entry_id}")
            now = datetime.now(UTC)
            entry.status = "ARCHIVED"
            entry.updated_at = now
            await session.flush()
            result_wiki, entries = await self._bump_revision(
                session, wiki, now=now, content_override=None
            )
            await session.commit()
            return {
                "wiki": wiki_to_dict(result_wiki, entries),
                "entry": entry_to_dict(entry),
            }

    async def freeze_wiki(self, session_id: str | UUID) -> dict[str, Any]:
        """冻结 Wiki（通常由 Session 完成触发）；已冻结则幂等返回。"""
        session_uuid = _to_uuid(session_id, label="session_id")
        async with self._session() as session:
            wiki = await self._get_wiki_orm(session, session_uuid, for_update=True)
            if wiki is None:
                raise WikiNotFoundError("Runtime Wiki 不存在")
            if wiki.frozen_at is None:
                wiki.frozen_at = datetime.now(UTC)
                wiki.updated_at = wiki.frozen_at
                await session.commit()
            entries = await self._load_entries(session, wiki.id)
            return wiki_to_dict(wiki, entries)

    async def unfreeze_wiki(self, session_id: str | UUID) -> dict[str, Any]:
        """显式解冻 Wiki（管理员/恢复路径）。"""
        session_uuid = _to_uuid(session_id, label="session_id")
        async with self._session() as session:
            wiki = await self._get_wiki_orm(session, session_uuid, for_update=True)
            if wiki is None:
                raise WikiNotFoundError("Runtime Wiki 不存在")
            if wiki.frozen_at is not None:
                wiki.frozen_at = None
                wiki.updated_at = datetime.now(UTC)
                await session.commit()
            entries = await self._load_entries(session, wiki.id)
            return wiki_to_dict(wiki, entries)

    async def restore_to_revision(
        self,
        session_id: str | UUID,
        target_revision: int,
        *,
        project_id: str | UUID | None = None,
    ) -> dict[str, Any]:
        """将 Wiki 对齐到指定 revision（Checkpoint 恢复）。

        - 当前 C == R：直接返回；
        - C > R：按快照 R 回滚条目与 content，删除 R 之后的快照，revision 重置为 R；
        - C < R：数据不一致，fail-fast 抛出 WikiRevisionMismatchError。
        """
        target = int(target_revision)
        if target < 0:
            raise WikiRevisionMismatchError(f"非法 wiki revision: {target}")
        session_uuid = _to_uuid(session_id, label="session_id")
        async with self._session() as session:
            wiki = await self._get_wiki_orm(session, session_uuid, for_update=True)
            if wiki is None:
                raise WikiNotFoundError("Runtime Wiki 不存在")
            self._check_project(wiki, project_id)
            current = int(wiki.revision or 0)
            if current < target:
                raise WikiRevisionMismatchError(
                    f"Wiki revision 落后于 Checkpoint: wiki={current} < checkpoint={target}"
                )
            if current == target:
                entries = await self._load_entries(session, wiki.id)
                return {
                    "wiki": wiki_to_dict(wiki, entries),
                    "previous_revision": current,
                    "target_revision": target,
                    "rolled_back": False,
                }

            snapshot_row = await self._get_revision_orm(session, wiki.id, target)
            if snapshot_row is None:
                raise WikiRevisionMismatchError(f"Wiki revision {target} 的快照不存在，无法恢复")
            snapshot = dict(snapshot_row.snapshot or {})
            now = datetime.now(UTC)

            # 删除当前条目并按快照重建
            await session.execute(
                delete(RuntimeWikiEntry).where(RuntimeWikiEntry.wiki_id == wiki.id)
            )
            for raw in snapshot.get("entries") or []:
                if not isinstance(raw, dict):
                    continue
                try:
                    entry_id = UUID(str(raw.get("id"))) if raw.get("id") else uuid4()
                except (ValueError, TypeError):
                    entry_id = uuid4()
                session.add(
                    RuntimeWikiEntry(
                        id=entry_id,
                        wiki_id=wiki.id,
                        section=str(raw.get("section") or ""),
                        key=str(raw.get("key") or ""),
                        content=str(raw.get("content") or ""),
                        tags=list(raw.get("tags") or []),
                        source_refs=list(raw.get("source_refs") or []),
                        confidence=float(raw.get("confidence", 0.5) or 0.0),
                        status=_normalize_status(raw.get("status"), "ACTIVE"),
                        memory_type=str(raw.get("memory_type") or "FACT"),
                        supersedes=raw.get("supersedes"),
                        conflicts_with=list(raw.get("conflicts_with") or []),
                        schema_version=str(raw.get("schema_version") or "v1"),
                        created_at=now,
                        updated_at=now,
                    )
                )
            # 删除目标之后的 revision 快照，保证恢复后 revision 唯一连续
            await session.execute(
                delete(RuntimeWikiRevision).where(
                    RuntimeWikiRevision.wiki_id == wiki.id,
                    RuntimeWikiRevision.revision > target,
                )
            )
            wiki.revision = target
            wiki.content = dict(snapshot.get("content") or {})
            wiki.frozen_at = None
            wiki.updated_at = now
            await session.commit()
            entries = await self._load_entries(session, wiki.id)
            return {
                "wiki": wiki_to_dict(wiki, entries),
                "previous_revision": current,
                "target_revision": target,
                "rolled_back": True,
            }

    # ── 生命周期 / 清理 ─────────────────────────────────────────

    async def cleanup_expired(
        self,
        *,
        retention_days: int = 30,
        reference_checker: Callable[[str, int], Any] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """清理已冻结且超过保留期的 Wiki；被长期知识引用则跳过。

        reference_checker(session_id, wiki_revision) 返回真值表示被引用、
        需保留（可返回 awaitable，本方法兼容同步/异步）。
        """
        cutoff = (now or datetime.now(UTC)) - timedelta(days=int(retention_days))
        checked = 0
        deleted = 0
        protected = 0
        async with self._session() as session:
            wikis = (
                (
                    await session.execute(
                        select(RuntimeWiki).where(
                            RuntimeWiki.frozen_at.is_not(None),
                            RuntimeWiki.frozen_at < cutoff,
                        )
                    )
                )
                .scalars()
                .all()
            )
            for wiki in wikis:
                checked += 1
                is_referenced = False
                if reference_checker is not None:
                    try:
                        result = reference_checker(
                            str(wiki.session_id),
                            int(wiki.revision or 0),
                            str(wiki.project_id),
                        )
                    except TypeError:
                        # 兼容旧两参数 checker
                        result = reference_checker(str(wiki.session_id), int(wiki.revision or 0))
                    if hasattr(result, "__await__"):
                        result = await result
                    is_referenced = bool(result)
                if is_referenced:
                    protected += 1
                    continue
                entries = await self._load_entries(session, wiki.id)
                metadata = {
                    "wiki_id": str(wiki.id),
                    "session_id": str(wiki.session_id),
                    "project_id": str(wiki.project_id),
                    "revision": int(wiki.revision or 0),
                    "frozen_at": _iso(wiki.frozen_at),
                    "cleaned_at": datetime.now(UTC).isoformat(),
                    "entry_refs": [
                        {
                            "id": str(e.id),
                            "section": e.section,
                            "key": e.key,
                            "memory_type": str(getattr(e, "memory_type", None) or "FACT"),
                            "source_refs": list(e.source_refs or []),
                        }
                        for e in entries
                    ],
                }
                from reqradar.cognitive_rt.domain.models import AnalysisAuditLog

                session.add(
                    AnalysisAuditLog(
                        project_id=wiki.project_id,
                        session_id=wiki.session_id,
                        actor="system:wiki-cleanup",
                        action="session_wiki.cleanup",
                        target_type="runtime_wiki",
                        target_id=str(wiki.id),
                        result="success",
                        context=metadata,
                    )
                )
                await session.execute(
                    delete(RuntimeWikiRevision).where(RuntimeWikiRevision.wiki_id == wiki.id)
                )
                await session.execute(
                    delete(RuntimeWikiEntry).where(RuntimeWikiEntry.wiki_id == wiki.id)
                )
                await session.delete(wiki)
                deleted += 1
            await session.commit()
        return {"checked": checked, "deleted": deleted, "protected": protected}

    # ── Session Wiki 检索 / 投影重建（v1.3） ────────────────────

    async def search_entries(
        self,
        session_id: str | UUID,
        *,
        project_id: str | UUID | None = None,
        section: str | None = None,
        key: str | None = None,
        keyword: str | None = None,
        memory_type: str | None = None,
        status: str | None = None,
        include_history: bool = False,
        min_confidence: float | None = None,
        max_confidence: float | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """按过滤条件检索条目（非向量/非语义）；默认仅 ACTIVE+CONFLICTED。"""
        session_uuid = _to_uuid(session_id, label="session_id")
        async with self._session() as session:
            wiki = await self._get_wiki_orm(session, session_uuid)
            if wiki is None:
                raise WikiNotFoundError(f"Session {session_id} 的 Runtime Wiki 不存在")
            self._check_project(wiki, project_id)
            entries = await self._load_entries(session, wiki.id)
            matched: list[dict[str, Any]] = []
            for entry in entries:
                data = entry_to_dict(entry)
                st = data["status"]
                if status:
                    if st != str(status).upper():
                        continue
                elif not include_history:
                    if st not in ("ACTIVE", "CONFLICTED"):
                        continue
                if section and entry.section != section:
                    continue
                if key and entry.key != key:
                    continue
                if memory_type and data["memory_type"] != str(memory_type).upper():
                    continue
                if keyword:
                    needle = str(keyword).lower()
                    if needle not in (entry.content or "").lower() and needle not in (entry.key or "").lower() and needle not in (entry.section or "").lower():
                        continue
                if min_confidence is not None and float(entry.confidence or 0.0) < float(min_confidence):
                    continue
                if max_confidence is not None and float(entry.confidence or 0.0) > float(max_confidence):
                    continue
                data["conflict_with_note"] = "该条目存在显式冲突，不得作为确定事实" if st == "CONFLICTED" else None
                matched.append(data)
            matched.sort(key=lambda x: (x.get("updated_at") or "", x.get("key") or ""), reverse=True)
            return matched[: int(limit)]

    async def rebuild_projection(
        self,
        session_id: str | UUID,
        *,
        project_id: str | UUID | None = None,
    ) -> dict[str, Any]:
        """以 runtime_wiki_entries 为事实源重建 runtime_wikis.content 投影。"""
        session_uuid = _to_uuid(session_id, label="session_id")
        async with self._session() as session:
            wiki = await self._get_wiki_orm(session, session_uuid, for_update=True)
            if wiki is None:
                raise WikiNotFoundError("Runtime Wiki 不存在")
            self._check_project(wiki, project_id)
            entries = await self._load_entries(session, wiki.id)
            wiki.content = _build_content(entries, previous_content=None, preserve_extra=False)
            wiki.updated_at = datetime.now(UTC)
            await session.commit()
            return wiki_to_dict(wiki, entries)

    # ── 内部辅助 ────────────────────────────────────────────────

    @staticmethod
    def _check_project(wiki: RuntimeWiki, project_id: str | UUID | None) -> None:
        if project_id is None:
            return
        project_uuid = _to_uuid(project_id, label="project_id")
        if wiki.project_id != project_uuid:
            raise WikiAccessError("Wiki 不属于当前项目")

    async def _get_wiki_orm(
        self,
        session: AsyncSession,
        session_uuid: UUID,
        *,
        for_update: bool = False,
    ) -> RuntimeWiki | None:
        stmt = select(RuntimeWiki).where(RuntimeWiki.session_id == session_uuid)
        if for_update:
            stmt = stmt.with_for_update()
        return (await session.execute(stmt)).scalar_one_or_none()

    @staticmethod
    async def _check_session_project(
        session: AsyncSession, session_uuid: UUID, project_uuid: UUID
    ) -> None:
        """校验 Session 实际归属项目，防止在未建 Wiki 时跨项目抢先创建。"""
        row = (
            await session.execute(
                select(CognitiveSession.project_id).where(
                    CognitiveSession.session_id == session_uuid
                )
            )
        ).one_or_none()
        if row is None:
            return
        session_project = row[0]
        if session_project is not None and session_project != project_uuid:
            raise WikiAccessError("Session 不属于当前项目")

    async def _ensure_wiki_in_session(
        self,
        session: AsyncSession,
        session_uuid: UUID,
        project_uuid: UUID,
        *,
        for_update: bool = False,
    ) -> RuntimeWiki:
        wiki = await self._get_wiki_orm(session, session_uuid, for_update=for_update)
        if wiki is not None:
            if wiki.project_id != project_uuid:
                raise WikiAccessError("Wiki 不属于当前项目")
            return wiki
        await self._check_session_project(session, session_uuid, project_uuid)
        now = datetime.now(UTC)
        wiki = RuntimeWiki(
            id=uuid4(),
            session_id=session_uuid,
            project_id=project_uuid,
            revision=0,
            content={},
            created_at=now,
            updated_at=now,
        )
        session.add(wiki)
        await session.flush()
        session.add(
            RuntimeWikiRevision(
                id=uuid4(),
                wiki_id=wiki.id,
                revision=0,
                snapshot={"content": {}, "entries": []},
                created_at=now,
            )
        )
        return wiki

    async def _load_entries(self, session: AsyncSession, wiki_id: UUID) -> list[RuntimeWikiEntry]:
        return list(
            (
                await session.execute(
                    select(RuntimeWikiEntry)
                    .where(RuntimeWikiEntry.wiki_id == wiki_id)
                    .order_by(
                        RuntimeWikiEntry.section,
                        RuntimeWikiEntry.key,
                    )
                )
            )
            .scalars()
            .all()
        )

    async def _get_revision_orm(
        self, session: AsyncSession, wiki_id: UUID, revision: int
    ) -> RuntimeWikiRevision | None:
        return (
            await session.execute(
                select(RuntimeWikiRevision).where(
                    RuntimeWikiRevision.wiki_id == wiki_id,
                    RuntimeWikiRevision.revision == revision,
                )
            )
        ).scalar_one_or_none()

    async def _sync_entries_from_content(
        self,
        session: AsyncSession,
        wiki: RuntimeWiki,
        content: dict[str, Any],
        *,
        now: datetime,
    ) -> None:
        """整文档写入时把 sections 结构同步为条目行，避免 content/entries 分叉。"""
        sections = content.get("sections")
        if not isinstance(sections, dict):
            return
        existing_entries = await self._load_entries(session, wiki.id)
        existing_map = {(e.section, e.key): e for e in existing_entries}
        keep: set[tuple[str, str]] = set()
        for raw_section, raw_keys in sections.items():
            if not isinstance(raw_keys, dict):
                continue
            section_name = str(raw_section)
            for raw_key, raw_value in raw_keys.items():
                key_name = str(raw_key)
                if not section_name or not key_name:
                    continue
                keep.add((section_name, key_name))
                if isinstance(raw_value, dict):
                    text = str(raw_value.get("content") or "")
                    tags_value = raw_value.get("tags")
                    refs_value = raw_value.get("source_refs")
                    confidence_raw = raw_value.get("confidence", 0.5)
                else:
                    text = str(raw_value if raw_value is not None else "")
                    tags_value = None
                    refs_value = None
                    confidence_raw = 0.5
                try:
                    confidence_value = float(confidence_raw)
                except (TypeError, ValueError):
                    confidence_value = 0.5
                confidence_value = max(0.0, min(1.0, confidence_value))
                entry = existing_map.get((section_name, key_name))
                if entry is None:
                    entry = RuntimeWikiEntry(
                        id=uuid4(),
                        wiki_id=wiki.id,
                        section=section_name,
                        key=key_name,
                        content=text,
                        tags=list(tags_value or []),
                        source_refs=list(refs_value or []),
                        confidence=confidence_value,
                        status="active",
                        created_at=now,
                        updated_at=now,
                    )
                    session.add(entry)
                else:
                    entry.content = text
                    entry.tags = list(
                        tags_value if isinstance(tags_value, list) else (entry.tags or [])
                    )
                    entry.source_refs = list(
                        refs_value if isinstance(refs_value, list) else (entry.source_refs or [])
                    )
                    entry.confidence = confidence_value
                    entry.status = "ACTIVE"
                    entry.updated_at = now
        for entry in existing_entries:
            if (entry.section, entry.key) not in keep and not _is_archived(entry.status):
                entry.status = "ARCHIVED"
                entry.updated_at = now

    async def _bump_revision(
        self,
        session: AsyncSession,
        wiki: RuntimeWiki,
        *,
        now: datetime,
        content_override: dict[str, Any] | None,
    ) -> tuple[RuntimeWiki, list[RuntimeWikiEntry]]:
        entries = await self._load_entries(session, wiki.id)
        new_revision = int(wiki.revision or 0) + 1
        content = (
            dict(content_override)
            if content_override is not None
            else _build_content(entries, previous_content=dict(wiki.content or {}))
        )
        wiki.revision = new_revision
        wiki.content = content
        wiki.updated_at = now
        session.add(
            RuntimeWikiRevision(
                id=uuid4(),
                wiki_id=wiki.id,
                revision=new_revision,
                snapshot={
                    "content": content,
                    "entries": [_entry_snapshot(e) for e in entries],
                },
                created_at=now,
            )
        )
        await session.flush()
        return wiki, entries


def _completion_properties(
    entity_type: str,
    title: str,
    content: str,
    raw_properties: dict[str, Any] | None,
    *,
    entry_id: str,
) -> dict[str, Any]:
    """用标题/正文补齐常见实体缺失的必填属性，避免 Agent 因字段名猜测触发 INVALID_INPUT。"""
    props = dict(raw_properties or {})
    body = content or title
    if entity_type == "Constraint":
        props.setdefault("constraint_type", "business_rule")
        props.setdefault("description", body)
    elif entity_type == "Risk":
        props.setdefault("risk_description", body)
        props.setdefault("severity", "medium")
    elif entity_type == "Incident":
        props.setdefault("incident_type", "analysis_observed")
        props.setdefault("severity", "medium")
        props.setdefault("summary", body)
    elif entity_type == "Glossary":
        props.setdefault("term", title)
        props.setdefault("definition", body)
    elif entity_type == "ModuleProfile":
        props.setdefault("module_name", title)
        props.setdefault("responsibility", body)
    elif entity_type == "Decision":
        props.setdefault("decision_id", f"wiki:{entry_id}")
        props.setdefault("decision", body)
    elif entity_type == "CodeSnippet":
        props.setdefault("name", title)
        props.setdefault("type", "module")
        props.setdefault("responsibility", body)
        props.setdefault("file_path", str(props.get("file_path") or "unknown"))
    elif entity_type == "Solution":
        props.setdefault("approach", body)
        props.setdefault("version", "v1")
    elif entity_type == "DesignIntent":
        props.setdefault("rationale", body)
        props.setdefault("trade_offs", "待补充")
    elif entity_type == "Pitfall":
        props.setdefault("symptom", title)
        props.setdefault("root_cause", body)
        props.setdefault("solution", body)
    return props


def build_wiki_promotion_item(
    *,
    entry: dict[str, Any],
    session_id: str,
    wiki_revision: int,
    entity_type: str,
    title: str,
    content: str | None = None,
    properties: dict[str, Any] | None = None,
    tags: list[str] | None = None,
    requested_by: str | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """构造 Runtime Wiki 条目 → knowledge-service 提交候选（含幂等 operation_id）。

    返回 (operation_id, items)。operation_id 固定为
    `{session_id}:wiki:{entry_id}:{wiki_revision}`，重复提交同一 entry/revision 幂等。
    """
    entry_id = str(entry.get("id") or "")
    if not entry_id:
        raise WikiValidationError("Wiki 条目缺少 id")
    source_refs = entry.get("source_refs") or []
    evidence_ids = [
        str(ref.get("evidence_id") or ref.get("id") or ref.get("source_ref"))
        for ref in source_refs
        if isinstance(ref, dict)
        and (ref.get("evidence_id") or ref.get("id") or ref.get("source_ref"))
    ]
    source: dict[str, Any] = {
        "origin": "analysis",
        "project_id": entry.get("project_id"),
        "session_id": session_id,
        "wiki_entry_id": entry_id,
        "wiki_revision": int(wiki_revision),
        "source_refs": source_refs,
    }
    if evidence_ids:
        source["evidence_id"] = evidence_ids[0]
    if requested_by:
        source["requested_by"] = requested_by
    from reqradar.knowledge_svc.knowledge.registry import canonical_node_type
    from reqradar.knowledge_svc.knowledge.schema import SchemaValidationError, validate_node

    canonical_type = canonical_node_type(entity_type)
    body_text = str(content if content is not None else entry.get("content") or "")
    completed_props = _completion_properties(
        canonical_type, title, body_text, properties, entry_id=entry_id
    )
    try:
        validate_node(canonical_type, completed_props)
    except SchemaValidationError as exc:
        raise WikiValidationError(f"候选属性不合规: {exc}") from exc
    item = {
        "item_type": "node",
        "action": "create",
        "entity_type": canonical_type,
        "payload": {
            "title": title,
            "content": body_text,
            "properties": completed_props,
            "tags": list(tags if tags is not None else (entry.get("tags") or [])),
            "source": source,
        },
    }
    operation_id = f"{session_id}:wiki:{entry_id}:{int(wiki_revision)}"
    return operation_id, [item]
