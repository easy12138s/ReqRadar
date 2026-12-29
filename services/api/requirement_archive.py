"""需求归档（Markdown zip）产品化导入：预览、落库与发布投影。

复用现有 RequirementDocument / RequirementRelease 需求模型与 ingestion 文档摄取链路
（L0 raw_context/chunks + content_hash），发布继续走 knowledge_outbox/sync_requirement。
"""

from __future__ import annotations

import hashlib
import html as html_lib
import io
import logging
import mimetypes
import os
import re
import uuid
import zipfile
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognition.tasks import write_operation_audit
from reqradar.ingestion.requirement_docs import (
    SUPPORTED_REQUIREMENT_EXTENSIONS,
    requirement_document_max_bytes,
)
from reqradar.kernel.enums import ReleaseStatus
from reqradar.kernel.models import RequirementDocument, RequirementRelease

MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_DOC_BYTES = 20 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_DOCS = 500
_DOC_EXTENSIONS = frozenset(SUPPORTED_REQUIREMENT_EXTENSIONS)
_MARKDOWN_EXTENSIONS = frozenset({".md", ".markdown"})
_PLAIN_TEXT_EXTENSIONS = frozenset({".md", ".markdown", ".txt"})
_HTML_EXTENSIONS = frozenset({".html", ".htm"})
logger = logging.getLogger(__name__)


def _safe_rel_path(name: str) -> str:
    raw = str(name or "").replace("\\", "/").strip()
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ValueError(f"归档包含非法路径: {name}")
    parts: list[str] = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError(f"归档包含非法路径: {name}")
        parts.append(part)
    if not parts:
        raise ValueError("归档包含空路径")
    if any(part.startswith(".") for part in parts[:-1]):
        raise ValueError(f"归档包含隐藏目录路径: {name}")
    return "/".join(parts)


def archive_document_filename(release_code: str, suffix: str = ".md") -> str:
    slug = re.sub(r"[^0-9A-Za-z_.\-\u4e00-\u9fff]+", "__", release_code).strip("_")[:80] or "requirement"
    digest = hashlib.sha256(release_code.encode("utf-8")).hexdigest()[:10]
    normalized_suffix = suffix.lower()
    if normalized_suffix not in _DOC_EXTENSIONS:
        normalized_suffix = ".md"
    return f"{slug}__{digest}{normalized_suffix}"


def parse_requirement_archive(data: bytes) -> list[dict[str, Any]]:
    """解析 zip 中的需求文档（支持 Markdown/PDF/Office/HTML/TXT，跳过 README 与隐藏文件）。"""
    if not data:
        raise ValueError("归档文件为空")
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ValueError(f"归档过大（上限 {MAX_ARCHIVE_BYTES // 1024 // 1024}MB）")
    docs: list[dict[str, Any]] = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("上传文件不是合法 zip 归档") from exc
    total_uncompressed = 0
    seen_release_codes: set[str] = set()
    infos = zf.infolist()
    max_doc_bytes = min(MAX_DOC_BYTES, requirement_document_max_bytes())
    if len(infos) > MAX_DOCS * 4 + 100:
        raise ValueError("归档条目数量过多")
    with zf:
        for info in infos:
            if info.is_dir():
                continue
            rel = _safe_rel_path(info.filename)
            base = rel.rsplit("/", 1)[-1]
            if base.startswith("."):
                continue
            suffix = os.path.splitext(base)[1].lower()
            if suffix not in _DOC_EXTENSIONS:
                continue
            stem = base[: -len(suffix)]
            if stem.lower() == "readme":
                continue
            if info.flag_bits & 0x1:
                raise ValueError("不支持加密的 zip 归档")
            if info.file_size > max_doc_bytes:
                raise ValueError(f"需求文档过大: {rel}")
            total_uncompressed += int(info.file_size or 0)
            if total_uncompressed > MAX_TOTAL_UNCOMPRESSED_BYTES:
                raise ValueError("需求归档解压后总大小超过限制")
            try:
                raw = zf.read(info)
            except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
                raise ValueError(f"归档读取失败: {rel}") from exc
            if len(raw) > max_doc_bytes:
                raise ValueError(f"需求文档过大: {rel}")
            text = raw.decode("utf-8", errors="replace") if suffix in _PLAIN_TEXT_EXTENSIONS else ""
            release_code = rel[: -len(suffix)].strip("/")
            if len(release_code) > 59:
                raise ValueError(
                    f"需求标识过长（release_code 上限 59 字符，requirement_key 需 <=64）: {release_code[:60]}"
                )
            if not release_code:
                raise ValueError(f"相对路径无法生成需求标识: {rel}")
            if release_code in seen_release_codes:
                raise ValueError(f"归档内存在重复需求标识: {release_code}")
            seen_release_codes.add(release_code)
            title = _extract_title(text, stem) if text else stem[:255]
            if not text and suffix in _HTML_EXTENSIONS:
                html_snippet = raw.decode("utf-8", errors="replace")[:65536]
                title = _extract_title(html_snippet, stem)
            docs.append(
                {
                    "relative_path": rel,
                    "collection": rel.rsplit("/", 1)[0] if "/" in rel else "",
                    "release_code": release_code,
                    "title": title,
                    "content": text,
                    "raw_bytes": raw,
                    "source_format": suffix.lstrip("."),
                    "suffix": suffix,
                    "content_hash": hashlib.sha256(raw).hexdigest(),
                    "size_bytes": len(raw),
                }
            )
            if len(docs) > MAX_DOCS:
                raise ValueError(f"归档需求文档数量过多（上限 {MAX_DOCS}）")
    docs.sort(key=lambda d: d["relative_path"])
    if not docs:
        raise ValueError(
            "归档中未找到可导入的需求文档（支持 "
            + ", ".join(sorted(_DOC_EXTENSIONS))
            + "）"
        )
    return docs


def _extract_title(text: str, fallback: str) -> str:
    for line in text.splitlines()[:40]:
        stripped = line.strip()
        if stripped.startswith("# "):
            title = stripped[2:].strip()
            if title:
                return title[:255]
    for pattern in (
        r"<title\b[^>]*>(.*?)</title\s*>",
        r"<h1\b[^>]*>(.*?)</h1\s*>",
    ):
        match = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
        if not match:
            continue
        cleaned = re.sub(r"<[^>]+>", " ", match.group(1))
        title = re.sub(r"\s+", " ", html_lib.unescape(cleaned)).strip()
        if title:
            return title[:255]
    return fallback[:255]


async def _existing_release_versions(
    session: AsyncSession, project_id: uuid.UUID, release_codes: list[str]
) -> dict[str, dict[str, Any]]:
    if not release_codes:
        return {}
    rows = (
        await session.execute(
            select(RequirementRelease)
            .where(
                RequirementRelease.project_id == project_id,
                RequirementRelease.release_code.in_(release_codes),
            )
            .order_by(RequirementRelease.release_code.asc(), RequirementRelease.version.desc())
        )
    ).scalars().all()
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.release_code in result:
            continue
        context = row.context_json if isinstance(row.context_json, dict) else {}
        result[row.release_code] = {
            "version": int(row.version),
            "content": row.content or "",
            "status": row.status,
            "archive_content_hash": str(
                context.get("archive_content_hash") or context.get("content_hash") or ""
            ),
        }
    return result


def _is_unchanged(prev: dict[str, Any] | None, doc: dict[str, Any]) -> bool:
    if not prev:
        return False
    if doc["suffix"] in _MARKDOWN_EXTENSIONS:
        return prev["content"] == doc["content"]
    stored_hash = str(prev.get("archive_content_hash") or "")
    if stored_hash:
        return stored_hash == doc["content_hash"]
    return bool(doc["content"]) and prev["content"] == doc["content"]


async def preview_archive(
    session: AsyncSession, project_id: uuid.UUID, data: bytes
) -> dict[str, Any]:
    docs = parse_requirement_archive(data)
    existing = await _existing_release_versions(
        session, project_id, sorted({d["release_code"] for d in docs})
    )
    items: list[dict[str, Any]] = []
    for doc in docs:
        prev = existing.get(doc["release_code"])
        same = _is_unchanged(prev, doc)
        current_version = prev["version"] if prev else 0
        items.append(
            {
                "relative_path": doc["relative_path"],
                "collection": doc["collection"],
                "release_code": doc["release_code"],
                "title": doc["title"],
                "source_format": doc["source_format"],
                "requires_conversion": doc["suffix"] not in _MARKDOWN_EXTENSIONS,
                "content_hash": doc["content_hash"],
                "size_bytes": doc["size_bytes"],
                "preview": doc["content"][:300],
                "existing_version": current_version,
                "next_version": current_version if same else current_version + 1,
                "unchanged": same,
            }
        )
    return {
        "project_id": str(project_id),
        "documents": items,
        "summary": {
            "total": len(items),
            "new": sum(1 for i in items if i["existing_version"] == 0),
            "updated": sum(
                1 for i in items if i["existing_version"] > 0 and not i["unchanged"]
            ),
            "unchanged": sum(1 for i in items if i["unchanged"]),
        },
    }


async def publish_requirement_release(
    session: AsyncSession,
    release: RequirementRelease,
    user: dict[str, Any] | None,
) -> str:
    """发布需求版本并写入 outbox（复用现有投影同步链路，不 commit）。"""
    from reqradar.infrastructure.knowledge_outbox import enqueue_outbox
    from services.api import knowledge_proxy

    if release.status == ReleaseStatus.PUBLISHED:
        raise HTTPException(status_code=409, detail="该版本已发布")
    previous_release = (
        await session.execute(
            select(RequirementRelease)
            .where(
                RequirementRelease.project_id == release.project_id,
                RequirementRelease.release_code == release.release_code,
                RequirementRelease.version < release.version,
                RequirementRelease.status == ReleaseStatus.PUBLISHED,
            )
            .order_by(RequirementRelease.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    release.status = ReleaseStatus.PUBLISHED
    release.published_at = datetime.now(UTC)
    operation_id = f"req-sync:release:{release.id}:v{release.version}"
    await enqueue_outbox(
        session,
        project_id=release.project_id,
        operation_id=operation_id,
        payload=knowledge_proxy.build_release_sync_payload(
            release,
            user,
            supersedes_external_id=str(previous_release.id) if previous_release else None,
        ),
    )
    await session.flush()
    return operation_id


async def _ingest_markdown_document(
    project_id: str,
    *,
    release_code: str,
    content: str,
) -> dict[str, Any]:
    ingestion_url = os.environ.get("INGESTION_SERVICE_URL", "http://localhost:8007")
    internal_key = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
    safe_filename = archive_document_filename(release_code)
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                f"{ingestion_url}/internal/v2/ingest/document",
                data={"project_id": project_id},
                files={"file": (safe_filename, content.encode("utf-8"), "text/markdown")},
                headers={"X-Internal-API-Key": internal_key},
            )
    except httpx.HTTPError as exc:
        raise RuntimeError(f"文档摄取服务不可用: {exc}") from exc
    if resp.status_code >= 400:
        raise RuntimeError(f"文档摄取失败: {resp.text[:300]}")
    return resp.json()


async def _ingest_archive_document(
    project_id: str,
    *,
    filename: str,
    content: bytes,
    mime: str,
) -> dict[str, Any]:
    """上传原始归档文档到 ingestion-service，复用 markitdown 转换与图片资产链路。"""
    ingestion_url = os.environ.get("INGESTION_SERVICE_URL", "http://localhost:8007")
    internal_key = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
    try:
        async with httpx.AsyncClient(timeout=180) as client:
            resp = await client.post(
                f"{ingestion_url}/internal/v2/ingest/document",
                data={
                    "project_id": project_id,
                    "role": "requirement",
                    "return_markdown": "true",
                },
                files={"file": (filename, content, mime)},
                headers={"X-Internal-API-Key": internal_key},
            )
    except httpx.HTTPError as exc:
        raise RuntimeError(f"文档摄取服务不可用: {exc}") from exc
    if resp.status_code >= 400:
        raise RuntimeError(f"文档摄取失败: {resp.text[:300]}")
    body = resp.json()
    if not isinstance(body, dict):
        raise RuntimeError("文档摄取响应格式非法")
    return body


async def _cleanup_l0_documents(
    project_id: str, raw_context_ids: list[str], *, attempts: int = 2
) -> None:
    """跨服务补偿：请求 ingestion-service 清理已写入的 L0 raw_context/chunks/文件。"""
    if not raw_context_ids:
        return
    ingestion_url = os.environ.get("INGESTION_SERVICE_URL", "http://localhost:8007")
    internal_key = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
    payload = {"project_id": str(project_id), "raw_context_ids": list(raw_context_ids)}
    last_error: BaseException | None = None
    for _ in range(max(1, attempts)):
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    f"{ingestion_url}/internal/v2/ingest/cleanup",
                    json=payload,
                    headers={"X-Internal-API-Key": internal_key},
                )
            if resp.status_code < 400:
                failed_files: list[Any] = []
                try:
                    body = resp.json()
                    if isinstance(body, dict) and isinstance(body.get("failed_files"), list):
                        failed_files = body["failed_files"]
                except ValueError:
                    failed_files = []
                if not failed_files:
                    return
                last_error = RuntimeError(
                    f"L0 清理部分文件失败: {failed_files[:3]}"
                )
                logger.warning(
                    "需求归档补偿清理返回文件删除失败，将在后续尝试重试: project=%s failed=%s",
                    project_id,
                    failed_files[:5],
                )
                continue
            last_error = RuntimeError(f"L0 清理失败: HTTP {resp.status_code} {resp.text[:200]}")
        except Exception as exc:  # noqa: BLE001 - 补偿清理失败只记录，不覆盖原始失败原因
            last_error = exc
    logger.warning(
        "需求归档失败后 L0 补偿清理未完成: project=%s raw_contexts=%d error=%s",
        project_id,
        len(raw_context_ids),
        last_error,
    )


async def import_archive(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    user: dict[str, Any],
    data: bytes,
    publish: bool = False,
) -> dict[str, Any]:
    """导入需求归档：每文档走 ingestion L0 摄取 → RequirementDocument + RequirementRelease。

    跨服务失败补偿：若中途摄取/落库失败，回滚主库事务并尽力调用 ingestion-service
    清理本次已写入的 L0 raw_context/chunks/原始文件，避免留下孤儿数据。
    """
    docs = parse_requirement_archive(data)
    user_uuid_raw = (user or {}).get("user_id")
    try:
        user_uuid = uuid.UUID(str(user_uuid_raw))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="无法识别当前用户") from exc
    existing = await _existing_release_versions(
        session, project_id, sorted({d["release_code"] for d in docs})
    )
    items: list[dict[str, Any]] = []
    ingested_raw_context_ids: list[str] = []
    try:
        for doc in docs:
            release_code = doc["release_code"]
            prev = existing.get(release_code)
            if _is_unchanged(prev, doc):
                items.append(
                    {
                        "release_code": release_code,
                        "relative_path": doc["relative_path"],
                        "title": doc["title"],
                        "source_format": doc["source_format"],
                        "status": "unchanged",
                        "version": prev["version"] if prev else 0,
                    }
                )
                continue
            version = (prev["version"] if prev else 0) + 1
            is_markdown_source = doc["suffix"] in _MARKDOWN_EXTENSIONS
            archive_filename = archive_document_filename(release_code, doc["suffix"])
            try:
                if is_markdown_source:
                    # 保留旧 Markdown 归档上传契约与稳定文档身份
                    archive_filename = archive_document_filename(release_code)
                    ingested = await _ingest_markdown_document(
                        str(project_id), release_code=release_code, content=doc["content"]
                    )
                    release_content = doc["content"]
                    release_title = doc["title"]
                else:
                    ingested = await _ingest_archive_document(
                        str(project_id),
                        filename=archive_filename,
                        content=doc["raw_bytes"],
                        mime=mimetypes.guess_type(archive_filename)[0]
                        or "application/octet-stream",
                    )
                    release_content = str(ingested.get("markdown_text") or "").strip()
                    if not release_content:
                        raise RuntimeError(
                            f"文档转换未返回 Markdown 正文: {doc['relative_path']}"
                        )
                    ingested_title = str(ingested.get("title") or "").strip()
                    filename_stem = os.path.splitext(archive_filename)[0]
                    if not ingested_title or ingested_title == filename_stem:
                        ingested_title = str(doc["title"] or ingested_title).strip()
                    release_title = (ingested_title or filename_stem or "未命名需求")[:255]
            except RuntimeError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
            content_hash = str(ingested.get("content_hash") or doc["content_hash"])
            raw_context_id = str(ingested.get("raw_context_id") or "")
            if raw_context_id:
                ingested_raw_context_ids.append(raw_context_id)
            document_identity = str(ingested.get("document_id") or "")
            source_id = str(ingested.get("source_id") or "")
            source_file: dict[str, Any] = {
                "role": "requirement",
                "relative_path": doc["relative_path"],
                "archive_filename": archive_filename,
                "source_format": doc["source_format"],
                "release_code": release_code,
                "content_hash": content_hash,
                "raw_context_id": raw_context_id,
                "document_id": document_identity,
                "source_id": source_id,
                "raw_context_ref": ingested.get("raw_context_id"),
            }
            for key in ("converted_uri", "converter", "converter_version"):
                if ingested.get(key):
                    source_file[key] = ingested.get(key)
            if ingested.get("assets"):
                source_file["assets"] = ingested.get("assets")
            if ingested.get("warnings"):
                source_file["conversion_warnings"] = ingested.get("warnings")
            source_files = [source_file]
            requirement_document = (
                await session.execute(
                    select(RequirementDocument).where(
                        RequirementDocument.project_id == project_id,
                        RequirementDocument.release_code == release_code,
                    )
                )
            ).scalar_one_or_none()
            if requirement_document is None:
                requirement_document = RequirementDocument(
                    project_id=project_id,
                    user_id=user_uuid,
                    title=release_title,
                    consolidated_text=release_content,
                    source_files=source_files,
                    status="ready",
                    version=version,
                    release_code=release_code,
                )
                session.add(requirement_document)
            else:
                requirement_document.title = release_title
                requirement_document.consolidated_text = release_content
                requirement_document.source_files = source_files
                requirement_document.status = "ready"
                requirement_document.version = version
            await session.flush()
            context_json: dict[str, Any] = {
                "relative_path": doc["relative_path"],
                "collection": doc["collection"],
                "source_format": doc["source_format"],
                "archive_filename": archive_filename,
                "archive_content_hash": doc["content_hash"],
                "requirement_document_id": requirement_document.id,
                "raw_context_id": raw_context_id,
                "document_id": document_identity,
                "source_id": source_id,
                "content_hash": content_hash,
            }
            for key in ("converted_uri", "converter", "converter_version"):
                if ingested.get(key):
                    context_json[key] = ingested.get(key)
            if ingested.get("assets"):
                context_json["assets"] = ingested.get("assets")
            if ingested.get("warnings"):
                context_json["conversion_warnings"] = ingested.get("warnings")
            release = RequirementRelease(
                project_id=project_id,
                user_id=user_uuid,
                release_code=release_code,
                version=version,
                title=release_title,
                content=release_content,
                context_json=context_json,
                status=ReleaseStatus.DRAFT,
            )
            session.add(release)
            await session.flush()
            operation_id = None
            if publish:
                operation_id = await publish_requirement_release(session, release, user)
            existing[release_code] = {
                "version": version,
                "content": release_content,
                "status": "published" if publish else "draft",
                "archive_content_hash": doc["content_hash"],
            }
            items.append(
                {
                    "release_id": release.id,
                    "release_code": release_code,
                    "relative_path": doc["relative_path"],
                    "title": release_title,
                    "source_format": doc["source_format"],
                    "archive_filename": archive_filename,
                    "version": version,
                    "status": "published" if publish else "draft",
                    "requirement_key": f"{release_code}:v{version}",
                    "content_hash": content_hash,
                    "raw_context_id": raw_context_id,
                    "document_id": document_identity,
                    "source_id": source_id,
                    "sync_operation_id": operation_id,
                }
            )
        summary = {
            "total": len(items),
            "created": sum(1 for i in items if i["status"] != "unchanged"),
            "unchanged": sum(1 for i in items if i["status"] == "unchanged"),
            "published": sum(1 for i in items if i["status"] == "published"),
        }
        await write_operation_audit(
            session,
            project_id=project_id,
            actor=str(user_uuid),
            action="import_requirement_archive",
            target_type="requirement_archive",
            detail={"summary": summary, "publish": bool(publish)},
        )
        await session.commit()
    except BaseException:
        # 保留原始异常（含 HTTPException/CancelledError）：回滚与跨服务补偿均为尽力而为。
        try:
            await session.rollback()
        except BaseException:  # noqa: BLE001
            logger.exception("需求归档失败后主库回滚失败: project=%s", project_id)
        try:
            await _cleanup_l0_documents(str(project_id), ingested_raw_context_ids)
        except BaseException:  # noqa: BLE001
            logger.exception("需求归档失败后 L0 补偿清理异常: project=%s", project_id)
        raise
    return {"project_id": str(project_id), "items": items, "summary": summary}
