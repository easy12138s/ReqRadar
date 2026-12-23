"""嵌入文本构造：从注册表读取各节点类型关键属性构造 facet。"""

from __future__ import annotations

from typing import Any

from reqradar.knowledge_svc.knowledge.registry import (
    EMBED_PROPERTY_FIELDS,
    canonical_node_type,
)

_EMBED_VALUE_MAX_LEN = 4096


def _render_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        rendered = " ".join(str(v) for v in value)
    elif isinstance(value, dict):
        rendered = " ".join(f"{k}={v}" for k, v in value.items())
    else:
        rendered = str(value)
    if len(rendered) > _EMBED_VALUE_MAX_LEN:
        rendered = rendered[:_EMBED_VALUE_MAX_LEN] + "..."
    return rendered


def build_embed_text(
    node_type: str,
    title: str,
    content: str,
    properties: dict[str, Any] | None,
) -> str:
    node_type = canonical_node_type(node_type)
    parts: list[str] = []
    if title:
        parts.append(title.strip())
    if content:
        parts.append(content.strip())
    if properties:
        for key in EMBED_PROPERTY_FIELDS.get(node_type, []):
            rendered = _render_value(properties.get(key))
            if rendered:
                parts.append(f"{key}: {rendered}")
    return "\n".join(parts)


FACET_CONTENT = "content"


def build_embed_facets(
    node_type: str,
    title: str,
    content: str,
    properties: dict[str, Any] | None,
) -> dict[str, str]:
    node_type = canonical_node_type(node_type)
    facets: dict[str, str] = {}
    content_parts: list[str] = []
    if title:
        content_parts.append(title.strip())
    if content:
        content_parts.append(content.strip())
    if content_parts:
        facets[FACET_CONTENT] = "\n".join(content_parts)

    if properties:
        for key in EMBED_PROPERTY_FIELDS.get(node_type, []):
            rendered = _render_value(properties.get(key))
            if rendered:
                facets[key] = f"{key}: {rendered}"
    return facets
