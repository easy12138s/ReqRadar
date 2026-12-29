"""需求草稿、再次分析与发布工作流（分析页核心需求入口）。"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognition.tasks import write_operation_audit
from reqradar.ingestion.requirement_docs import requirement_publish_v2_enabled
from reqradar.kernel.enums import ReleaseStatus
from reqradar.kernel.models import (
    CognitiveSession,
    RawContext,
    RequirementDocument,
    RequirementRelease,
)
from reqradar.knowledge_svc.knowledge.schema import (
    SchemaValidationError,
    validate_edge_endpoints,
    validate_edge_type,
)

_RELEASE_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./-]{0,58}$")


def is_publish_v2_enabled() -> bool:
    return requirement_publish_v2_enabled()


def generate_release_code() -> str:
    return f"REQ-{uuid.uuid4().hex[:12].upper()}"


def normalize_release_code(value: str | None) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    if not _RELEASE_CODE_RE.match(raw):
        raise HTTPException(
            status_code=400,
            detail="release_code 非法：仅允许字母/数字/下划线/点/斜杠/中划线，长度不超过 59",
        )
    return raw


def _user_uuid(user: dict[str, Any]) -> uuid.UUID:
    try:
        return uuid.UUID(str(user.get("user_id")))
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=401, detail="无法识别当前用户") from exc


def requirement_document_to_dict(
    doc: RequirementDocument,
    *,
    latest_release: RequirementRelease | None = None,
) -> dict[str, Any]:
    return {
        "id": doc.id,
        "project_id": str(doc.project_id),
        "user_id": str(doc.user_id),
        "title": doc.title or "",
        "content": doc.consolidated_text or "",
        "release_code": doc.release_code or (latest_release.release_code if latest_release else None),
        "status": doc.status or "draft",
        "version": int(doc.version or 1),
        "source_files": doc.source_files or [],
        "latest_release_id": latest_release.id if latest_release else None,
        "latest_version": int(latest_release.version) if latest_release else 0,
        "latest_release_status": latest_release.status if latest_release else None,
        "latest_published_at": (
            latest_release.published_at.isoformat()
            if latest_release and latest_release.published_at
            else None
        ),
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
        "updated_at": doc.updated_at.isoformat() if doc.updated_at else None,
    }


def release_to_dict(release: RequirementRelease) -> dict[str, Any]:
    return {
        "id": release.id,
        "project_id": str(release.project_id),
        "release_code": release.release_code,
        "version": int(release.version),
        "title": release.title or "",
        "content": release.content or "",
        "status": release.status,
        "context_json": release.context_json or {},
        "published_at": release.published_at.isoformat() if release.published_at else None,
        "archived_at": release.archived_at.isoformat() if release.archived_at else None,
        "created_at": release.created_at.isoformat() if release.created_at else None,
        "updated_at": release.updated_at.isoformat() if release.updated_at else None,
    }


async def _find_legacy_releases_for_document(
    session: AsyncSession,
    project_id: uuid.UUID,
    document_id: int,
) -> list[RequirementRelease]:
    rows = list(
        (
            await session.execute(
                select(RequirementRelease)
                .where(RequirementRelease.project_id == project_id)
                .order_by(RequirementRelease.version.desc(), RequirementRelease.id.desc())
            )
        )
        .scalars()
        .all()
    )
    matched: list[RequirementRelease] = []
    for rel in rows:
        context = rel.context_json if isinstance(rel.context_json, dict) else {}
        if str(context.get("requirement_document_id") or "") == str(document_id):
            matched.append(rel)
    return matched


async def get_latest_release(
    session: AsyncSession,
    project_id: uuid.UUID,
    release_code: str,
) -> RequirementRelease | None:
    return (
        await session.execute(
            select(RequirementRelease)
            .where(
                RequirementRelease.project_id == project_id,
                RequirementRelease.release_code == release_code,
            )
            .order_by(RequirementRelease.version.desc(), RequirementRelease.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def get_latest_published_release(
    session: AsyncSession,
    project_id: uuid.UUID,
    release_code: str,
) -> RequirementRelease | None:
    return (
        await session.execute(
            select(RequirementRelease)
            .where(
                RequirementRelease.project_id == project_id,
                RequirementRelease.release_code == release_code,
                RequirementRelease.status == ReleaseStatus.PUBLISHED,
            )
            .order_by(RequirementRelease.version.desc(), RequirementRelease.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def list_requirements(
    session: AsyncSession,
    project_id: uuid.UUID,
    *,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    docs = list(
        (
            await session.execute(
                select(RequirementDocument)
                .where(RequirementDocument.project_id == project_id)
                .order_by(RequirementDocument.updated_at.desc(), RequirementDocument.id.desc())
                .limit(max(1, min(int(limit), 200)))
                .offset(max(0, int(offset)))
            )
        )
        .scalars()
        .all()
    )
    codes = sorted({doc.release_code for doc in docs if doc.release_code})
    latest_by_code: dict[str, RequirementRelease] = {}
    legacy_by_doc: dict[int, RequirementRelease] = {}
    doc_ids = [int(doc.id) for doc in docs]

    def _pick_latest(current: RequirementRelease | None, candidate: RequirementRelease) -> RequirementRelease:
        if current is None:
            return candidate
        cand_pub = candidate.status == ReleaseStatus.PUBLISHED
        cur_pub = current.status == ReleaseStatus.PUBLISHED
        if cand_pub and not cur_pub:
            return candidate
        if cand_pub == cur_pub and int(candidate.version) >= int(current.version):
            return candidate
        return current

    if doc_ids:
        all_releases = list(
            (
                await session.execute(
                    select(RequirementRelease)
                    .where(RequirementRelease.project_id == project_id)
                    .order_by(RequirementRelease.version.asc(), RequirementRelease.id.asc())
                )
            )
            .scalars()
            .all()
        )
        for rel in all_releases:
            context = rel.context_json if isinstance(rel.context_json, dict) else {}
            ctx_doc_id = str(context.get("requirement_document_id") or "")
            if ctx_doc_id.isdigit() and int(ctx_doc_id) in doc_ids:
                legacy_by_doc[int(ctx_doc_id)] = _pick_latest(
                    legacy_by_doc.get(int(ctx_doc_id)), rel
                )
    if codes:
        releases = list(
            (
                await session.execute(
                    select(RequirementRelease)
                    .where(
                        RequirementRelease.project_id == project_id,
                        RequirementRelease.release_code.in_(codes),
                    )
                    .order_by(RequirementRelease.version.asc(), RequirementRelease.id.asc())
                )
            )
            .scalars()
            .all()
        )
        for rel in releases:
            latest_by_code[rel.release_code] = _pick_latest(
                latest_by_code.get(rel.release_code), rel
            )
    items = [
        requirement_document_to_dict(
            doc,
            latest_release=latest_by_code.get(doc.release_code or "")
            or legacy_by_doc.get(int(doc.id)),
        )
        for doc in docs
    ]
    return {"items": items, "total": len(items), "limit": limit, "offset": offset}


async def get_requirement_detail(
    session: AsyncSession,
    project_id: uuid.UUID,
    requirement_document_id: int,
) -> dict[str, Any]:
    doc = (
        await session.execute(
            select(RequirementDocument).where(
                RequirementDocument.project_id == project_id,
                RequirementDocument.id == int(requirement_document_id),
            )
        )
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=404, detail="需求文档不存在")
    release_code = doc.release_code
    legacy_releases = await _find_legacy_releases_for_document(session, project_id, int(doc.id))
    latest: RequirementRelease | None = None
    releases: list[RequirementRelease] = []
    if release_code:
        latest = await get_latest_published_release(session, project_id, release_code)
        releases = list(
            (
                await session.execute(
                    select(RequirementRelease)
                    .where(
                        RequirementRelease.project_id == project_id,
                        RequirementRelease.release_code == release_code,
                    )
                    .order_by(RequirementRelease.version.desc(), RequirementRelease.id.desc())
                )
            )
            .scalars()
            .all()
        )
        if latest is None and releases:
            latest = next((rel for rel in releases if rel.status == ReleaseStatus.PUBLISHED), None)
        if not releases:
            releases = legacy_releases
    else:
        releases = legacy_releases
        latest = next((rel for rel in releases if rel.status == ReleaseStatus.PUBLISHED), None)
        if latest is None:
            latest = next((rel for rel in releases if rel.release_code), None)
    result = requirement_document_to_dict(doc, latest_release=latest)
    result["releases"] = [release_to_dict(rel) for rel in releases]
    result["latest_release"] = release_to_dict(latest) if latest else None
    return result


async def create_parsed_requirement_draft(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    user: dict[str, Any],
    title: str,
    content: str,
    source_file: dict[str, Any],
    requirement_document_id: int | None = None,
    release_code: str | None = None,
) -> RequirementDocument:
    user_id = _user_uuid(user)
    doc: RequirementDocument | None = None
    if requirement_document_id is not None:
        doc = (
            await session.execute(
                select(RequirementDocument).where(
                    RequirementDocument.project_id == project_id,
                    RequirementDocument.id == int(requirement_document_id),
                )
            )
        ).scalar_one_or_none()
        if doc is None:
            raise HTTPException(status_code=404, detail="需求文档不存在")
        if doc.status == "archived":
            raise HTTPException(status_code=409, detail="已归档需求不允许编辑")
        doc.title = title[:255]
        doc.consolidated_text = content
        doc.source_files = [source_file]
        doc.status = "draft"
        doc.version = int(doc.version or 1) + 1
        if release_code and not doc.release_code:
            doc.release_code = release_code
        doc.updated_at = datetime.now(UTC)
        await session.flush()
        return doc

    normalized_code = normalize_release_code(release_code) or generate_release_code()
    existing_code = (
        await session.execute(
            select(RequirementDocument).where(
                RequirementDocument.project_id == project_id,
                RequirementDocument.release_code == normalized_code,
            )
        )
    ).scalar_one_or_none()
    if existing_code is not None:
        raise HTTPException(status_code=409, detail=f"release_code {normalized_code} 已存在")
    doc = RequirementDocument(
        project_id=project_id,
        user_id=user_id,
        title=title[:255],
        consolidated_text=content,
        source_files=[source_file],
        status="draft",
        version=1,
        release_code=normalized_code,
    )
    session.add(doc)
    await session.flush()
    return doc


async def create_text_requirement_draft(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    user: dict[str, Any],
    title: str,
    content: str,
    requirement_document_id: int | None = None,
    release_code: str | None = None,
) -> RequirementDocument:
    clean_title = str(title or "").strip()
    clean_content = str(content or "").strip()
    if not clean_title:
        raise HTTPException(status_code=400, detail="需求标题不能为空")
    if len(clean_content) < 10:
        raise HTTPException(status_code=400, detail="需求正文至少需要 10 个字符")
    if requirement_document_id is not None:
        existing = await get_requirement_detail(session, project_id, requirement_document_id)
        source_files = existing.get("source_files") or []
        # 直接填写正文时主来源就是正文，不再保留旧的主文档引用，避免歧义
        source_files = [
            {
                "role": "requirement_text",
                "content_hash": _content_hash(clean_content),
                "title": clean_title,
            }
        ]
        return await create_parsed_requirement_draft(
            session,
            project_id=project_id,
            user=user,
            title=clean_title,
            content=clean_content,
            source_file=source_files[0],
            requirement_document_id=requirement_document_id,
            release_code=release_code,
        )
    return await create_parsed_requirement_draft(
        session,
        project_id=project_id,
        user=user,
        title=clean_title,
        content=clean_content,
        source_file={
            "role": "requirement_text",
            "content_hash": _content_hash(clean_content),
            "title": clean_title,
        },
        release_code=release_code,
    )


def _content_hash(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _normalize_doc_refs(source_files: Any) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    if not isinstance(source_files, list):
        return refs
    for item in source_files:
        if not isinstance(item, dict):
            continue
        ref: dict[str, Any] = {}
        for key in (
            "raw_context_id",
            "content_hash",
            "document_id",
            "source_id",
            "section_path",
            "filename",
        ):
            value = item.get(key)
            if value not in (None, ""):
                ref[key] = str(value)
        if ref.get("raw_context_id") or ref.get("document_id") or ref.get("title"):
            refs.append(ref)
    return refs


async def _resolve_doc_refs(
    session: AsyncSession,
    project_id: uuid.UUID,
    refs: list[dict[str, Any]],
    *,
    strict: bool,
) -> list[dict[str, Any]]:
    """补齐并校验文档引用（knowledge-service 要求 raw_context_id + content_hash）。"""
    resolved: list[dict[str, Any]] = []
    for ref in refs:
        raw_id = str(ref.get("raw_context_id") or "").strip()
        if not raw_id:
            if strict:
                raise HTTPException(status_code=400, detail="确认的需求文档引用缺少 raw_context_id")
            continue
        content_hash = str(ref.get("content_hash") or "").strip()
        row: RawContext | None = None
        try:
            raw_uuid = uuid.UUID(raw_id)
        except ValueError:
            raw_uuid = None
        if raw_uuid is not None:
            row = (
                await session.execute(
                    select(RawContext).where(
                        RawContext.id == raw_uuid,
                        RawContext.project_id == project_id,
                        RawContext.type == "document",
                    )
                )
            ).scalar_one_or_none()
        if row is None and strict:
            raise HTTPException(
                status_code=400,
                detail=f"确认的需求文档引用无效或不属于当前项目: {raw_id}",
            )
        if row is not None:
            metadata = row.metadata_ if isinstance(row.metadata_, dict) else {}
            content_hash = content_hash or str(row.content_hash or "").strip()
            cleaned: dict[str, Any] = {
                "raw_context_id": raw_id,
                "content_hash": content_hash,
            }
            filename = str(ref.get("filename") or row.original_filename or "").strip()
            if filename:
                cleaned["filename"] = filename
            for key in ("document_id", "source_id", "section_path"):
                value = ref.get(key) or metadata.get(key)
                if value not in (None, ""):
                    cleaned[key] = str(value)
        else:
            cleaned = dict(ref)
            cleaned["raw_context_id"] = raw_id
            cleaned["content_hash"] = content_hash
        if not cleaned.get("content_hash"):
            if strict:
                raise HTTPException(
                    status_code=400,
                    detail=f"确认的需求文档引用缺少 content_hash: {raw_id}",
                )
            continue
        resolved.append(cleaned)
    return resolved


def _sanitize_evidence(items: Any) -> list[dict[str, Any]]:
    allowed = (
        "evidence_id",
        "kind",
        "type",
        "source_uri",
        "source_display_name",
        "excerpt",
        "observed_at",
        "session_id",
        "source_revision",
        "confidence",
    )
    cleaned: list[dict[str, Any]] = []
    if not isinstance(items, list):
        return cleaned
    for item in items:
        if not isinstance(item, dict):
            continue
        entry: dict[str, Any] = {}
        for key in allowed:
            value = item.get(key)
            if value is None:
                continue
            if key == "excerpt":
                entry[key] = str(value)[:500]
            elif key == "confidence":
                try:
                    entry[key] = max(0.0, min(1.0, float(value)))
                except (TypeError, ValueError):
                    continue
            else:
                entry[key] = str(value)
        if entry:
            cleaned.append(entry)
        if len(cleaned) >= 20:
            break
    return cleaned


async def resolve_related_relations(
    *,
    user: dict[str, Any],
    project_id: str,
    confirmed_knowledge_node_ids: Any,
    knowledge_detail_loader: Any,
) -> list[dict[str, Any]]:
    relations: list[dict[str, Any]] = []
    if not isinstance(confirmed_knowledge_node_ids, list):
        return relations
    seen: set[tuple[str, str]] = set()
    for raw in confirmed_knowledge_node_ids[:50]:
        node_id = ""
        edge_type = "relates_to"
        if isinstance(raw, str):
            node_id = raw.strip()
        elif isinstance(raw, dict):
            node_id = str(raw.get("node_id") or raw.get("id") or "").strip()
            edge_type = str(raw.get("edge_type") or "relates_to").strip()
        if not node_id:
            continue
        try:
            validate_edge_type(edge_type)
        except SchemaValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            detail = await knowledge_detail_loader(user, project_id, node_id)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=400, detail=f"确认的历史知识节点无效或不属于当前项目: {node_id}"
            ) from exc
        node_type = str(
            detail.get("node_type") or detail.get("knowledge_type") or ""
        ).strip()
        try:
            validate_edge_endpoints(edge_type, "Requirement", node_type)
        except SchemaValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        key = (node_id, edge_type)
        if key in seen:
            continue
        seen.add(key)
        relations.append(
            {
                "target_node_id": node_id,
                "target_node_type": node_type,
                "edge_type": edge_type,
                "relation_basis": "analysis_confirmed",
            }
        )
        if len(relations) >= 50:
            break
    return relations


async def publish_requirement_for_project(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    user: dict[str, Any],
    body: dict[str, Any],
    knowledge_detail_loader: Any,
) -> dict[str, Any]:
    """从需求草稿/session 快照发布原始需求版本（不做研发资产/代码挂载）。"""
    from services.api import knowledge_proxy
    from services.api.requirement_archive import publish_requirement_release

    doc_id_raw = body.get("requirement_document_id")
    if doc_id_raw is None:
        raise HTTPException(status_code=400, detail="requirement_document_id 必填")
    try:
        doc_id = int(doc_id_raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="requirement_document_id 非法") from exc
    doc = (
        await session.execute(
            select(RequirementDocument).where(
                RequirementDocument.project_id == project_id,
                RequirementDocument.id == doc_id,
            )
        )
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=404, detail="需求文档不存在")
    if doc.status == "archived":
        raise HTTPException(status_code=409, detail="已归档需求不允许发布")

    snapshot: dict[str, Any] = {}
    session_row: CognitiveSession | None = None
    session_id = str(body.get("session_id") or "").strip()
    if session_id:
        try:
            sid = uuid.UUID(session_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="session_id 非法") from exc
        session_row = await session.get(CognitiveSession, sid)
        if session_row is None or str(session_row.project_id) != str(project_id):
            raise HTTPException(status_code=404, detail="分析会话不存在或不属于当前项目")
        config = session_row.config if isinstance(session_row.config, dict) else {}
        if isinstance(config.get("requirement_draft"), dict):
            snapshot = dict(config["requirement_draft"])
        if config.get("requirement_document_id") not in (None, doc.id):
            raise HTTPException(status_code=409, detail="分析会话绑定的需求文档不匹配")

    draft_title = str(snapshot.get("title") or doc.title or "").strip()
    draft_content = str(snapshot.get("content") or doc.consolidated_text or "").strip()
    title = str(body.get("title") if body.get("title") is not None else draft_title).strip()
    content = str(body.get("content") if body.get("content") is not None else draft_content).strip()
    if not title:
        raise HTTPException(status_code=400, detail="需求标题不能为空")
    if not content:
        raise HTTPException(status_code=400, detail="需求正文不能为空")

    legacy_releases = (
        await _find_legacy_releases_for_document(session, project_id, int(doc.id))
        if not doc.release_code
        else []
    )
    legacy_release_code = next(
        (rel.release_code for rel in legacy_releases if rel.release_code), None
    )
    release_code = (
        normalize_release_code(body.get("release_code"))
        or doc.release_code
        or legacy_release_code
        or generate_release_code()
    )
    if doc.release_code and doc.release_code != release_code:
        raise HTTPException(status_code=400, detail="不允许变更需求的 release_code")
    if not doc.release_code:
        doc.release_code = release_code
        await session.flush()
    latest = await get_latest_published_release(session, project_id, release_code)
    requested_base = body.get("base_release_id")
    if latest is None:
        if requested_base not in (None, "", 0, "0"):
            raise HTTPException(
                status_code=409, detail="基线版本不存在：该需求尚未发布过版本，请刷新后重试"
            )
    else:
        try:
            requested_base_int = int(requested_base) if requested_base is not None else None
        except (TypeError, ValueError):
            requested_base_int = None
        if requested_base_int != latest.id:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": {
                        "code": "RELEASE_BASE_CONFLICT",
                        "message": f"需求已存在更新已发布版本 v{latest.version}，请刷新基线后重试",
                        "latest_release_id": latest.id,
                        "latest_version": latest.version,
                        "release_code": release_code,
                    }
                },
            )

    snapshot_files = (
        snapshot.get("source_files")
        if isinstance(snapshot.get("source_files"), list)
        else doc.source_files
    )
    doc_refs = await _resolve_doc_refs(
        session,
        project_id,
        _normalize_doc_refs(snapshot_files),
        strict=False,
    )
    if isinstance(body.get("confirmed_doc_refs"), list):
        doc_refs.extend(
            await _resolve_doc_refs(
                session,
                project_id,
                _normalize_doc_refs(body.get("confirmed_doc_refs")),
                strict=True,
            )
        )
    # 去重
    unique_refs: list[dict[str, Any]] = []
    seen_refs: set[str] = set()
    for ref in doc_refs:
        key = str(ref.get("raw_context_id") or ref.get("document_id") or ref.get("title") or "")
        if key and key not in seen_refs:
            seen_refs.add(key)
            unique_refs.append(ref)
    doc_refs = unique_refs

    evidence = _sanitize_evidence(body.get("confirmed_evidence") or snapshot.get("confirmed_evidence"))
    relations = await resolve_related_relations(
        user=user,
        project_id=str(project_id),
        confirmed_knowledge_node_ids=body.get("confirmed_knowledge_node_ids"),
        knowledge_detail_loader=knowledge_detail_loader,
    )

    priority = str(body.get("priority") or snapshot.get("priority") or "P2").strip().upper()
    if priority not in {"P0", "P1", "P2", "P3"}:
        raise HTTPException(status_code=400, detail="priority 必须为 P0/P1/P2/P3")
    module = str(body.get("module") or snapshot.get("module") or "general").strip() or "general"
    acceptance_criteria = body.get("acceptance_criteria")
    if acceptance_criteria is None:
        acceptance_criteria = snapshot.get("acceptance_criteria")
    source_doc = str(
        body.get("source_doc")
        or snapshot.get("source_doc")
        or (doc_refs[0].get("filename") if doc_refs else "")
        or release_code
    )[:255]
    analysis_summary = str(body.get("analysis_summary") or snapshot.get("analysis_summary") or "")[:4000]

    version = int(latest.version) + 1 if latest is not None else 1
    context_json: dict[str, Any] = {
        "requirement_document_id": doc.id,
        "priority": priority,
        "module": module,
        "source_doc": source_doc,
        "analysis_session_id": session_id or None,
        "base_release_id": latest.id if latest is not None else None,
        "doc_refs": doc_refs,
        "evidence": evidence,
        "related_relations": relations,
        "analysis_summary": analysis_summary,
    }
    if acceptance_criteria not in (None, ""):
        context_json["acceptance_criteria"] = str(acceptance_criteria)
    if doc_refs:
        # 兼容 build_release_sync_payload 的单 doc_ref 读取
        first_ref = doc_refs[0]
        if first_ref.get("raw_context_id") and first_ref.get("content_hash"):
            context_json["raw_context_id"] = first_ref["raw_context_id"]
            context_json["content_hash"] = first_ref["content_hash"]
        if first_ref.get("document_id"):
            context_json["document_id"] = first_ref["document_id"]
        if first_ref.get("source_id"):
            context_json["source_id"] = first_ref["source_id"]
    release = RequirementRelease(
        project_id=project_id,
        user_id=_user_uuid(user),
        release_code=release_code,
        version=version,
        title=title[:255],
        content=content,
        context_json=context_json,
        status=ReleaseStatus.DRAFT,
    )
    session.add(release)
    await session.flush()
    operation_id = await publish_requirement_release(session, release, user)
    if session_row is not None:
        updated_config = dict(session_row.config or {})
        updated_config["base_release_id"] = release.id
        updated_config["latest_release_id"] = release.id
        updated_config["published_version"] = version
        session_row.config = updated_config
    doc.title = title[:255]
    doc.consolidated_text = content
    doc.source_files = snapshot_files if isinstance(snapshot_files, list) else doc.source_files
    doc.status = "ready"
    doc.updated_at = datetime.now(UTC)
    await write_operation_audit(
        session,
        project_id=project_id,
        actor=str(user.get("user_id") or user.get("username") or "unknown"),
        action="publish_requirement",
        target_type="requirement_release",
        target_id=str(release.id),
        detail={
            "requirement_document_id": doc.id,
            "release_code": release_code,
            "version": version,
            "base_release_id": latest.id if latest is not None else None,
            "session_id": session_id or None,
            "confirmed_relations": len(relations),
            "confirmed_evidence": len(evidence),
        },
    )
    await session.commit()
    await session.refresh(release)
    try:
        await knowledge_proxy.create_watermark(
            user,
            str(project_id),
            {
                "label": f"requirement_publish:{release_code}:v{version}"[:128],
                "source_revisions": {
                    ref.get("source_id") or ref.get("document_id") or f"doc:{ref.get('raw_context_id')}": ref.get("content_hash")
                    for ref in doc_refs
                    if ref.get("content_hash")
                },
            },
        )
    except Exception:  # noqa: BLE001 - 水位失败不阻断发布
        pass
    result = release_to_dict(release)
    result["knowledge_sync_operation_id"] = operation_id
    result["requirement_key"] = f"{release_code}:v{version}"
    result["base_release_id"] = latest.id if latest is not None else None
    return result
