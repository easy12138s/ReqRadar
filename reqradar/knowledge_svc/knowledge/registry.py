"""知识本体注册表 — ReqRadar 单一 NodeTypeDef / EdgeTypeDef 定义。

新增节点/边类型只需在此登记，schema 校验、embedding facet、rerank 字段、冲突 identity、
图屏障等由注册表派生，避免多处硬编码漂移。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

Severity = Literal["low", "medium", "high", "critical"]


@dataclass(frozen=True)
class NodeTypeDef:
    name: str
    required_fields: frozenset[str]
    optional_fields: frozenset[str]
    enums: Mapping[str, frozenset[str]] = field(default_factory=dict)
    attribution: Literal["project_required", "optional"] = "project_required"
    project_nullable: bool = False
    key_allocator: str | None = None
    embed_fields: tuple[str, ...] = ()
    rerank_extra_fields: tuple[str, ...] = ()
    fts_fields: tuple[str, ...] = ()
    identity_fields: tuple[str, ...] = ()
    identity_normalizer: Literal["exact", "casefold_trim"] = "exact"
    context_barrier: bool = False
    searchable: bool = True
    approvable: bool = True
    legacy_aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class EdgeTypeDef:
    name: str
    allowed_sources: frozenset[str] | None = None
    allowed_targets: frozenset[str] | None = None
    property_keys: frozenset[str] | None = None
    directed: bool = True
    participates_in_impact: bool = False


PRIORITY_ENUM = frozenset({"P0", "P1", "P2", "P3"})
SEVERITY_ENUM = frozenset({"P0", "P1", "P2", "P3"})
BASIC_SEVERITY_ENUM = frozenset({"low", "medium", "high", "critical"})
CODE_SNIPPET_TYPE_ENUM = frozenset({"class", "function", "module"})
MODULE_KIND_ENUM = frozenset({"business", "code_directory"})

NODE_TYPE_DEFS: dict[str, NodeTypeDef] = {
    # ── MemLake 保留类型 ──────────────────────────────────────────────
    "ProjectProfile": NodeTypeDef(
        name="ProjectProfile",
        required_fields=frozenset({"name", "description", "tech_stack", "architecture"}),
        optional_fields=frozenset({"conventions", "team", "work_dir", "repo"}),
        embed_fields=("name", "description", "tech_stack", "architecture", "work_dir", "repo"),
        fts_fields=("name", "description", "tech_stack", "architecture", "work_dir", "repo"),
        identity_fields=("name",),
        identity_normalizer="casefold_trim",
        context_barrier=True,
        legacy_aliases=("project_profile", "pattern"),
    ),
    "Requirement": NodeTypeDef(
        name="Requirement",
        required_fields=frozenset({"priority", "module"}),
        optional_fields=frozenset(
            {
                "acceptance_criteria",
                "source_doc",
                "version",
                "external_id",
                "source_document_id",
                "supersedes_external_id",
                "version_of_external_id",
            }
        ),
        enums={"priority": PRIORITY_ENUM},
        key_allocator="project_requirement_key",
        embed_fields=("priority", "module", "acceptance_criteria"),
        fts_fields=("module", "acceptance_criteria", "external_id"),
        identity_fields=(),
        legacy_aliases=("requirement",),
    ),
    "CodeSnippet": NodeTypeDef(
        name="CodeSnippet",
        required_fields=frozenset({"name", "type", "responsibility", "file_path"}),
        optional_fields=frozenset({"signature", "snippet", "language"}),
        enums={"type": CODE_SNIPPET_TYPE_ENUM},
        embed_fields=("name", "type", "responsibility", "file_path", "language"),
        rerank_extra_fields=("signature", "snippet"),
        fts_fields=("name", "signature", "file_path", "responsibility", "language", "snippet"),
        identity_fields=("name", "file_path"),
        legacy_aliases=("code_snippet",),
    ),
    "Solution": NodeTypeDef(
        name="Solution",
        required_fields=frozenset({"approach", "version"}),
        optional_fields=frozenset({"alternatives"}),
        embed_fields=("approach", "version", "alternatives"),
        fts_fields=("approach", "version", "alternatives"),
        identity_fields=("approach",),
        legacy_aliases=("solution",),
    ),
    "DesignIntent": NodeTypeDef(
        name="DesignIntent",
        required_fields=frozenset({"rationale", "trade_offs"}),
        optional_fields=frozenset({"references"}),
        embed_fields=("rationale", "trade_offs", "references"),
        fts_fields=("rationale", "trade_offs", "references"),
        identity_fields=("rationale",),
        legacy_aliases=("design_intent",),
    ),
    "Decision": NodeTypeDef(
        name="Decision",
        required_fields=frozenset({"decision_id", "decision"}),
        optional_fields=frozenset({"context", "consequences", "status", "stage"}),
        embed_fields=("decision_id", "decision"),
        fts_fields=("decision_id", "decision"),
        identity_fields=("decision_id",),
        legacy_aliases=("decision", "historical_decision"),
    ),
    "Pitfall": NodeTypeDef(
        name="Pitfall",
        required_fields=frozenset({"symptom", "root_cause", "solution"}),
        optional_fields=frozenset({"severity"}),
        enums={"severity": SEVERITY_ENUM},
        embed_fields=("symptom", "root_cause", "solution", "severity"),
        fts_fields=("symptom", "root_cause", "solution", "severity"),
        identity_fields=("symptom",),
        legacy_aliases=("pitfall",),
    ),
    # ── ReqRadar 显式新增类型 ────────────────────────────────────────
    "ModuleProfile": NodeTypeDef(
        name="ModuleProfile",
        required_fields=frozenset({"module_name", "responsibility"}),
        optional_fields=frozenset(
            {
                "paths",
                "owner",
                "depends_on_modules",
                "tech_stack",
                "entry_points",
                "module_kind",
                "business_domain",
                "boundary",
                "inputs",
                "outputs",
                "related_requirements",
            }
        ),
        enums={"module_kind": MODULE_KIND_ENUM},
        embed_fields=(
            "module_name",
            "responsibility",
            "tech_stack",
            "paths",
            "business_domain",
            "boundary",
        ),
        fts_fields=(
            "module_name",
            "responsibility",
            "paths",
            "owner",
            "tech_stack",
            "entry_points",
            "depends_on_modules",
            "business_domain",
            "boundary",
        ),
        identity_fields=("module_name",),
        legacy_aliases=("module_profile",),
    ),
    "Constraint": NodeTypeDef(
        name="Constraint",
        required_fields=frozenset({"constraint_type", "description"}),
        optional_fields=frozenset({"scope", "rationale", "severity", "source_doc"}),
        enums={"severity": BASIC_SEVERITY_ENUM},
        embed_fields=("constraint_type", "description", "scope", "rationale"),
        fts_fields=("constraint_type", "description", "scope", "rationale", "source_doc"),
        identity_fields=("constraint_type", "scope"),
        legacy_aliases=("constraint", "architecture_constraint"),
    ),
    "Glossary": NodeTypeDef(
        name="Glossary",
        required_fields=frozenset({"term", "definition"}),
        optional_fields=frozenset({"aliases", "domain", "module", "examples"}),
        embed_fields=("term", "definition", "aliases", "domain"),
        fts_fields=("term", "definition", "aliases", "domain", "module", "examples"),
        identity_fields=("term",),
        identity_normalizer="casefold_trim",
        legacy_aliases=("glossary", "GlossaryTerm"),
    ),
    "Risk": NodeTypeDef(
        name="Risk",
        required_fields=frozenset({"risk_description", "severity"}),
        optional_fields=frozenset(
            {"risk_type", "likelihood", "mitigation", "affected_modules", "status"}
        ),
        enums={"severity": BASIC_SEVERITY_ENUM},
        embed_fields=("risk_description", "risk_type", "severity", "mitigation"),
        fts_fields=(
            "risk_description",
            "risk_type",
            "severity",
            "likelihood",
            "mitigation",
            "affected_modules",
            "status",
        ),
        identity_fields=("risk_description",),
        legacy_aliases=("risk",),
    ),
    "Incident": NodeTypeDef(
        name="Incident",
        required_fields=frozenset({"incident_type", "severity", "summary"}),
        optional_fields=frozenset(
            {"occurred_at", "root_cause", "resolution", "affected_modules", "source_doc"}
        ),
        enums={"severity": BASIC_SEVERITY_ENUM},
        embed_fields=("incident_type", "summary", "root_cause", "resolution", "severity"),
        fts_fields=(
            "incident_type",
            "summary",
            "occurred_at",
            "root_cause",
            "resolution",
            "affected_modules",
            "severity",
            "source_doc",
        ),
        identity_fields=("incident_type", "summary"),
        legacy_aliases=("incident",),
    ),
}

_ALL_NODE_TYPES: frozenset[str] = frozenset(NODE_TYPE_DEFS)
_KNOWLEDGE_ASSET_TYPES = frozenset(
    {
        "CodeSnippet",
        "Solution",
        "DesignIntent",
        "Decision",
        "Pitfall",
        "Risk",
        "Incident",
        "Constraint",
        "Glossary",
        "ModuleProfile",
        "ProjectProfile",
        "Requirement",
    }
)
_RISK_TYPES = frozenset({"Risk", "Incident", "Pitfall"})

EDGE_TYPE_DEFS: dict[str, EdgeTypeDef] = {
    "implements": EdgeTypeDef(
        "implements",
        allowed_sources=frozenset({"Requirement"}),
        allowed_targets=frozenset({"CodeSnippet", "Solution"}),
    ),
    "depends_on": EdgeTypeDef(
        "depends_on",
        allowed_sources=frozenset({"ModuleProfile", "CodeSnippet", "Solution"}),
        allowed_targets=frozenset({"ModuleProfile", "CodeSnippet", "Solution"}),
    ),
    "realized_by": EdgeTypeDef(
        "realized_by",
        allowed_sources=frozenset({"CodeSnippet"}),
        allowed_targets=frozenset({"Solution"}),
    ),
    "embodies": EdgeTypeDef(
        "embodies",
        allowed_sources=frozenset({"Solution"}),
        allowed_targets=frozenset({"DesignIntent"}),
    ),
    "traces_to": EdgeTypeDef(
        "traces_to",
        allowed_sources=_ALL_NODE_TYPES,
        allowed_targets=_ALL_NODE_TYPES,
    ),
    "conflicts_with": EdgeTypeDef(
        "conflicts_with",
        allowed_sources=_ALL_NODE_TYPES,
        allowed_targets=_ALL_NODE_TYPES,
    ),
    "duplicates": EdgeTypeDef(
        "duplicates",
        allowed_sources=_ALL_NODE_TYPES,
        allowed_targets=_ALL_NODE_TYPES,
    ),
    "relates_to": EdgeTypeDef(
        "relates_to",
        allowed_sources=_ALL_NODE_TYPES,
        allowed_targets=_ALL_NODE_TYPES,
    ),
    "supersedes": EdgeTypeDef(
        "supersedes",
        allowed_sources=_ALL_NODE_TYPES,
        allowed_targets=_ALL_NODE_TYPES,
    ),
    "version_of": EdgeTypeDef(
        "version_of",
        allowed_sources=frozenset(
            {
                "Requirement",
                "ProjectProfile",
                "ModuleProfile",
                "Constraint",
                "Glossary",
                "Decision",
                "Solution",
            }
        ),
        allowed_targets=frozenset(
            {
                "Requirement",
                "ProjectProfile",
                "ModuleProfile",
                "Constraint",
                "Glossary",
                "Decision",
                "Solution",
            }
        ),
    ),
    "described_by": EdgeTypeDef(
        "described_by",
        allowed_sources=_ALL_NODE_TYPES,
        allowed_targets=frozenset(
            {
                "Pitfall",
                "DesignIntent",
                "Decision",
                "Incident",
                "Risk",
                "Constraint",
                "Glossary",
            }
        ),
    ),
    "references": EdgeTypeDef(
        "references",
        allowed_sources=_ALL_NODE_TYPES,
        allowed_targets=_ALL_NODE_TYPES,
    ),
    # ReqRadar 扩展边
    "derived_from": EdgeTypeDef(
        "derived_from",
        allowed_sources=frozenset(
            {
                "Requirement",
                "Risk",
                "Incident",
                "Decision",
                "Glossary",
                "ModuleProfile",
                "Constraint",
            }
        ),
        allowed_targets=_ALL_NODE_TYPES,
    ),
    "impacts": EdgeTypeDef(
        "impacts",
        allowed_sources=frozenset(
            {"Risk", "Incident", "Constraint", "Decision", "Requirement", "ModuleProfile"}
        ),
        allowed_targets=_ALL_NODE_TYPES,
    ),
    "affects": EdgeTypeDef(
        "affects",
        allowed_sources=_ALL_NODE_TYPES,
        allowed_targets=_ALL_NODE_TYPES,
    ),
    "evolves_from": EdgeTypeDef(
        "evolves_from",
        allowed_sources=_ALL_NODE_TYPES,
        allowed_targets=_ALL_NODE_TYPES,
    ),
    "mitigates": EdgeTypeDef(
        "mitigates",
        allowed_sources=frozenset(
            {"Solution", "Decision", "Constraint", "ModuleProfile", "Requirement"}
        ),
        allowed_targets=_RISK_TYPES,
    ),
    "violates": EdgeTypeDef(
        "violates",
        allowed_sources=frozenset(
            {"CodeSnippet", "Solution", "DesignIntent", "Requirement", "Decision", "ModuleProfile"}
        ),
        allowed_targets=frozenset({"Constraint"}),
    ),
    "corroborates": EdgeTypeDef(
        "corroborates",
        allowed_sources=_ALL_NODE_TYPES,
        allowed_targets=_ALL_NODE_TYPES,
    ),
}

NODE_TYPES: frozenset[str] = frozenset(NODE_TYPE_DEFS)
EDGE_TYPES: frozenset[str] = frozenset(EDGE_TYPE_DEFS)

NODE_SCHEMA: dict[str, set[str]] = {
    name: set(defn.required_fields) for name, defn in NODE_TYPE_DEFS.items()
}
ALLOWED_FIELDS: dict[str, set[str]] = {
    name: set(defn.required_fields | defn.optional_fields) for name, defn in NODE_TYPE_DEFS.items()
}
EMBED_PROPERTY_FIELDS: dict[str, list[str]] = {
    name: list(defn.embed_fields) for name, defn in NODE_TYPE_DEFS.items()
}
KEY_IDENTITY_FIELDS: dict[str, list[str]] = {
    name: list(defn.identity_fields) for name, defn in NODE_TYPE_DEFS.items()
}
RERANK_EXTRA_FIELDS: dict[str, tuple[str, ...]] = {
    name: defn.rerank_extra_fields
    for name, defn in NODE_TYPE_DEFS.items()
    if defn.rerank_extra_fields
}
CONTEXT_BARRIER_TYPES: frozenset[str] = frozenset(
    name for name, defn in NODE_TYPE_DEFS.items() if defn.context_barrier
)

# 旧类型/别名 → 规范类型名（仅兼容边界使用，存储/图 label 使用规范名）
LEGACY_TYPE_ALIASES: dict[str, str] = {}
for _name, _defn in NODE_TYPE_DEFS.items():
    for _alias in _defn.legacy_aliases:
        LEGACY_TYPE_ALIASES[_alias] = _name


def canonical_node_type(node_type: str) -> str:
    if node_type in NODE_TYPE_DEFS:
        return node_type
    return LEGACY_TYPE_ALIASES.get(node_type, node_type)


def legacy_node_type(node_type: str | None) -> str:
    """返回前端/旧接口使用的 legacy 类型名；无别名时回退规范名小写。"""
    if not node_type:
        return ""
    canonical = canonical_node_type(str(node_type))
    defn = NODE_TYPE_DEFS.get(canonical)
    if defn and defn.legacy_aliases:
        return defn.legacy_aliases[0]
    return canonical.lower()


def get_node_def(node_type: str) -> NodeTypeDef:
    canonical = canonical_node_type(node_type)
    if canonical not in NODE_TYPE_DEFS:
        raise KeyError(f"未知节点类型: {node_type}")
    return NODE_TYPE_DEFS[canonical]
