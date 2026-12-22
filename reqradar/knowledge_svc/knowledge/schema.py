"""节点属性 Schema 校验（基于统一注册表）。

NodeTypeDef/EdgeTypeDef 定义见 registry.py；本模块只提供通用校验引擎。
"""

from __future__ import annotations

import re
from typing import Any

from reqradar.knowledge_svc.knowledge.registry import (
    ALLOWED_FIELDS,
    BASIC_SEVERITY_ENUM,
    CODE_SNIPPET_TYPE_ENUM,
    EDGE_TYPE_DEFS,
    EDGE_TYPES,
    KEY_IDENTITY_FIELDS,
    NODE_SCHEMA,
    NODE_TYPES,
    PRIORITY_ENUM,
    SEVERITY_ENUM,
    canonical_node_type,
    get_node_def,
)

# 图遍历深度上界：与工具层校验同值（query_tools 5）
MAX_TRAVERSAL_DEPTH = 5


class SchemaValidationError(Exception):
    """节点属性或边类型校验失败时抛出。"""


def validate_node_type(node_type: str) -> None:
    canonical = canonical_node_type(node_type)
    if canonical not in NODE_TYPES:
        raise SchemaValidationError(
            f"非法节点类型: {node_type}，合法类型: {sorted(NODE_TYPES)}"
        )


def validate_node(node_type: str, properties: dict[str, Any]) -> None:
    canonical = canonical_node_type(node_type)
    validate_node_type(canonical)

    if not isinstance(properties, dict):
        raise SchemaValidationError(
            f"properties 必须为 dict，实际类型: {type(properties).__name__}"
        )

    defn = get_node_def(canonical)
    required = set(defn.required_fields)
    missing = required - set(properties.keys())
    if missing:
        raise SchemaValidationError(
            f"节点 {canonical} 缺失必填字段: {sorted(missing)}，"
            f"必填字段: {sorted(required)}"
        )

    allowed = set(defn.required_fields | defn.optional_fields)
    unknown = set(properties.keys()) - allowed
    if unknown:
        raise SchemaValidationError(
            f"节点 {canonical} 含未知字段: {sorted(unknown)}，"
            f"合法字段: {sorted(allowed)}"
        )

    for field_name, enum_values in defn.enums.items():
        if field_name in properties and properties[field_name] not in enum_values:
            raise SchemaValidationError(
                f"节点 {canonical} 的 {field_name} 非法: {properties[field_name]!r}，"
                f"合法值: {sorted(enum_values)}"
            )


def validate_edge_type(edge_type: str) -> None:
    if edge_type not in EDGE_TYPES:
        raise SchemaValidationError(
            f"非法边类型: {edge_type}，合法类型: {sorted(EDGE_TYPES)}"
        )


def validate_edge_endpoints(
    edge_type: str, from_type: str, to_type: str
) -> None:
    """按注册表校验边端点类型（allowed_sources / allowed_targets）。"""
    validate_edge_type(edge_type)
    defn = EDGE_TYPE_DEFS[edge_type]
    if defn.allowed_sources is not None and from_type not in defn.allowed_sources:
        raise SchemaValidationError(
            f"边 {edge_type} 不允许源节点类型 {from_type}，"
            f"合法源类型: {sorted(defn.allowed_sources)}"
        )
    if defn.allowed_targets is not None and to_type not in defn.allowed_targets:
        raise SchemaValidationError(
            f"边 {edge_type} 不允许目标节点类型 {to_type}，"
            f"合法目标类型: {sorted(defn.allowed_targets)}"
        )


EDGE_PROP_KEY_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
RESERVED_EDGE_PROP_KEYS: frozenset[str] = frozenset({"from_id", "to_id"})


def validate_edge_properties(properties: dict[str, Any] | None) -> None:
    for key in properties or {}:
        if key in RESERVED_EDGE_PROP_KEYS:
            raise SchemaValidationError(
                f"非法边属性键: {key}，from_id/to_id 为保留字"
            )
        if not EDGE_PROP_KEY_RE.match(str(key)):
            raise SchemaValidationError(
                f"非法边属性键: {key}，仅允许字母/数字/下划线且首字符为字母或下划线"
            )


def validate_attribution(
    node_type: str,
    *,
    system_id: Any = None,
    project_id: Any = None,
) -> None:
    """ReqRadar 适配：统一以 project_id 为唯一归属范围（不保留 MemLake system 域）。

    所有节点类型必须归属 project；system_id 参数仅为兼容旧调用签名保留，不参与校验。
    """
    canonical = canonical_node_type(node_type)
    defn = get_node_def(canonical)
    if defn.attribution == "project_required" and not project_id:
        raise SchemaValidationError(
            f"节点类型 {canonical} 必须归属 project（project_id 必填）"
        )
