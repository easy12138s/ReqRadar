"""项目已摄取文档（RawContext/Chunk）读取与名称匹配辅助。"""

from __future__ import annotations

import os
from typing import Any


def full_project_documents_enabled() -> bool:
    """兼容回退开关：开启后未绑定需求文档的会话仍全量注入项目文档。"""
    raw = os.environ.get("ANALYSIS_FULL_PROJECT_DOCUMENTS_ENABLED")
    if raw is None:
        return False
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def analysis_query_embedding_enabled() -> bool:
    """是否尝试用共享 embedding 服务生成分析检索查询向量（失败自动降级关键词）。"""
    raw = os.environ.get("ANALYSIS_QUERY_EMBEDDING_ENABLED")
    if raw is not None:
        return raw.strip().lower() not in {"0", "false", "no", "off", ""}
    return bool(
        os.environ.get("EMBEDDING_SERVICE_URL")
        or os.environ.get("EMBEDDING_HOST")
        or os.environ.get("EMBEDDING_PORT")
    )


def document_filenames(documents: list[dict[str, Any]] | None) -> list[str]:
    names: list[str] = []
    for doc in documents or []:
        if not isinstance(doc, dict):
            continue
        name = str(doc.get("filename") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def document_text(doc: dict[str, Any]) -> str:
    filename = str(doc.get("filename") or "document").strip() or "document"
    lines = [f"# {filename}"]
    chunks = doc.get("chunks") if isinstance(doc.get("chunks"), list) else []
    for chunk in chunks:
        if not isinstance(chunk, dict):
            continue
        content = str(chunk.get("content") or "").strip()
        if not content:
            continue
        section = str(chunk.get("section_path") or "").strip()
        if section:
            lines.append(f"\n## {section}")
        lines.append(content)
    return "\n".join(lines)


def format_documents_for_prompt(
    documents: list[dict[str, Any]] | None, *, max_chars: int = 12000
) -> str:
    """把项目文档拼接为受控长度的 Prompt 上下文（无文档返回空串）。"""
    if not documents:
        return ""
    parts: list[str] = []
    used = 0
    for doc in documents:
        if not isinstance(doc, dict):
            continue
        text = document_text(doc)
        if not text.strip():
            continue
        remaining = max_chars - used
        if remaining <= 0:
            break
        if len(text) > remaining:
            text = text[:remaining] + "\n...(文档内容已截断)"
        parts.append(text)
        used += len(text) + 2
    return "\n\n".join(parts)


def match_document(
    documents: list[dict[str, Any]] | None, requested_path: str
) -> dict[str, Any] | None:
    """按完整名/文件名/后缀/包含关系匹配已摄取文档，兼容 Agent 猜测的路径前缀。"""
    raw = str(requested_path or "").strip().replace("\\", "/")
    while raw.startswith("./"):
        raw = raw[2:]
    raw = raw.lstrip("/")
    if not raw:
        return None
    requested = raw.lower()
    requested_base = requested.rsplit("/", 1)[-1]
    best: dict[str, Any] | None = None
    best_score = 0
    for doc in documents or []:
        if not isinstance(doc, dict):
            continue
        filename = str(doc.get("filename") or "").strip().replace("\\", "/").lstrip("/")
        if not filename:
            continue
        lower = filename.lower()
        base = lower.rsplit("/", 1)[-1]
        if requested == lower or requested_base == base:
            score = 4
        elif lower.endswith("/" + requested_base) or lower.endswith(requested_base):
            score = 3
        elif requested_base and requested_base in lower:
            score = 2
        elif lower in requested:
            score = 1
        else:
            continue
        if score > best_score:
            best = doc
            best_score = score
    return best
