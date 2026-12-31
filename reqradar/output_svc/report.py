"""无状态渲染/导出：仅渲染已冻结 ArtifactRevision 内容（不调用 LLM、不读 final_report_data）。"""

from __future__ import annotations

import html
import json
import re
from typing import Any

from reqradar.cognitive_rt.artifacts.frontmatter import split_frontmatter


def render_markdown_to_html(markdown_text: str) -> str:
    text = str(markdown_text or "")
    lines = []
    in_code = False
    for raw in text.splitlines():
        line = raw
        if line.strip().startswith("```"):
            in_code = not in_code
            lines.append("<pre><code>" if in_code else "</code></pre>")
            continue
        if in_code:
            lines.append(html.escape(line))
            continue
        if line.startswith("### "):
            lines.append(f"<h3>{html.escape(line[4:])}</h3>")
        elif line.startswith("## "):
            lines.append(f"<h2>{html.escape(line[3:])}</h2>")
        elif line.startswith("# "):
            lines.append(f"<h1>{html.escape(line[2:])}</h1>")
        elif re.match(r"^\s*[-*]\s+", line):
            lines.append(f"<li>{html.escape(re.sub(r'^\s*[-*]\s+', '', line))}</li>")
        elif line.strip():
            lines.append(f"<p>{html.escape(line)}</p>")
    body = "\n".join(lines)
    return f"<!doctype html><html><head><meta charset=\"utf-8\"></head><body>{body}</body></html>"


def render_revision(
    revision_content: str,
    *,
    output_format: str = "markdown",
    template_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> str:
    fmt = str(output_format or "markdown").lower()
    if fmt in ("markdown", "md"):
        return str(revision_content or "")
    if fmt == "html":
        return render_markdown_to_html(str(revision_content or ""))
    if fmt == "json":
        try:
            fm, body = split_frontmatter(revision_content)
        except Exception:  # noqa: BLE001
            fm, body = {}, str(revision_content or "")
        return json.dumps(
            {
                "format": "json",
                "template_id": template_id,
                "frontmatter": fm,
                "body": body,
                "metadata": dict(metadata or {}),
            },
            ensure_ascii=False,
            indent=2,
        )
    raise ValueError(f"不支持的输出格式: {output_format}")


__all__ = ["render_markdown_to_html", "render_revision"]
