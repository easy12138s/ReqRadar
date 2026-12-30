"""分析会话需求输入快照格式化：按来源分组组装主需求上下文。"""

from __future__ import annotations

from typing import Any


def release_ids_from_inputs(requirement_inputs: Any) -> list[int]:
    if not isinstance(requirement_inputs, list):
        return []
    ids: list[int] = []
    for item in requirement_inputs:
        if not isinstance(item, dict) or item.get("kind") != "published":
            continue
        try:
            release_id = int(item.get("release_id"))
        except (TypeError, ValueError):
            continue
        if release_id not in ids:
            ids.append(release_id)
    return ids


def format_requirement_inputs(
    requirement_inputs: Any,
    *,
    analysis_focus: str = "",
    fallback_text: str = "",
) -> str:
    """把 requirement_inputs 快照组装为带来源分组的主需求文本。"""
    sections: list[str] = []
    if isinstance(requirement_inputs, list):
        for item in requirement_inputs:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("kind") or "")
            if kind == "published":
                title = str(item.get("title") or "未命名需求").strip()
                release_code = str(item.get("release_code") or "").strip()
                version = item.get("version")
                label = f"{release_code} v{version}" if release_code else f"v{version or '?'}"
                chunks = [
                    chunk
                    for chunk in (item.get("selected_chunks") or [])
                    if isinstance(chunk, dict) and str(chunk.get("content") or "").strip()
                ]
                chunks.sort(
                    key=lambda chunk: (
                        int(chunk.get("position") or 0),
                        str(chunk.get("section_path") or ""),
                    )
                )
                lines = [f"## 需求来源：{title}（{label}）"]
                for chunk in chunks:
                    path = str(chunk.get("section_path") or "").strip()
                    if path:
                        lines.append(f"### {path}")
                    lines.append(str(chunk.get("content") or "").strip())
                if len(lines) > 1:
                    sections.append("\n\n".join(lines))
            elif kind == "draft":
                title = str(item.get("title") or "新需求草稿").strip()
                content = str(item.get("content") or "").strip()
                if content:
                    sections.append(f"## 新需求草稿：{title}\n\n{content}")
    text = "\n\n".join(sections).strip() or str(fallback_text or "").strip()
    if analysis_focus:
        text = f"{text}\n\n[分析重点/变更说明]\n{analysis_focus}"
    return text
