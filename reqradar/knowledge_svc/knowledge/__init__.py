"""知识图谱存储模块：Schema 校验 + ORM 模型 + GraphStore 抽象 + Repository 业务接口。

公共接口导出（供 gateway/approval 等上层模块使用）：
- Schema 校验：NODE_TYPES、EDGE_TYPES、validate_node、validate_edge_type、SchemaValidationError
- Repository 业务：create_node、get_node、update_node、add_edge、
  list_nodes_by_project、NodeNotFoundError
- 图存储抽象与实现：GraphStore、AGEGraphStore、get_graph_store
- ORM 模型：KnowledgeNode

导出按需懒加载：仅需 Schema/注册表的轻量调用方（如 cognitive-rt 的知识候选沉淀）
不应因导入本包而被迫加载 pgvector/ORM/AGE 依赖。
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str | None]] = {
    # Schema
    "NODE_TYPES": ("reqradar.knowledge_svc.knowledge.schema", "NODE_TYPES"),
    "EDGE_TYPES": ("reqradar.knowledge_svc.knowledge.schema", "EDGE_TYPES"),
    "validate_node": ("reqradar.knowledge_svc.knowledge.schema", "validate_node"),
    "validate_edge_type": ("reqradar.knowledge_svc.knowledge.schema", "validate_edge_type"),
    "SchemaValidationError": (
        "reqradar.knowledge_svc.knowledge.schema",
        "SchemaValidationError",
    ),
    # Models
    "KnowledgeNode": ("reqradar.knowledge_svc.knowledge.models", "KnowledgeNode"),
    # GraphStore
    "GraphStore": ("reqradar.knowledge_svc.knowledge.graph_store", "GraphStore"),
    "AGEGraphStore": ("reqradar.knowledge_svc.knowledge.age_store", "AGEGraphStore"),
    "get_graph_store": ("reqradar.knowledge_svc.knowledge.age_store", "get_graph_store"),
    # Repository
    "create_node": ("reqradar.knowledge_svc.knowledge.repository", "create_node"),
    "get_node": ("reqradar.knowledge_svc.knowledge.repository", "get_node"),
    "get_nodes_by_ids": ("reqradar.knowledge_svc.knowledge.repository", "get_nodes_by_ids"),
    "update_node": ("reqradar.knowledge_svc.knowledge.repository", "update_node"),
    "add_edge": ("reqradar.knowledge_svc.knowledge.repository", "add_edge"),
    "list_nodes_by_project": (
        "reqradar.knowledge_svc.knowledge.repository",
        "list_nodes_by_project",
    ),
    "NodeNotFoundError": ("reqradar.knowledge_svc.knowledge.repository", "NodeNotFoundError"),
}

__all__ = list(_LAZY_EXPORTS)


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr = target
    module = import_module(module_name)
    value = module if attr is None else getattr(module, attr)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
