"""MCP 工具统一注册元数据。

工具注册、tools/list 可见性、tools/call 授权、工具目录、文档与权限测试
统一以本模块为唯一事实来源。新增工具未声明元数据时默认拒绝注册与调用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

TOOL_CATEGORIES = {
    "project": "项目认知",
    "search": "检索",
    "context": "上下文",
    "impact": "影响分析",
    "write": "知识写入",
    "approval": "提交与审批",
    "runtime": "分析运行时",
    "governance": "知识治理",
}


@dataclass(frozen=True)
class ToolSpec:
    """单个 MCP 工具的完整元数据。"""

    name: str
    category: str
    description: str
    scopes: tuple[str, ...] = ("read",)
    roles: frozenset[str] | None = None
    visibility: str = "dev"  # dev: 默认 Dev 工具面；pm/admin: 受控治理工具
    deprecated: bool = False
    default_visible: bool = True
    examples: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    output_profile: str = "detail_level: summary|standard|full"
    input_schema: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )

    def to_catalog_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "category_label": TOOL_CATEGORIES.get(self.category, self.category),
            "description": self.description,
            "scopes": list(self.scopes),
            "roles": sorted(self.roles) if self.roles is not None else ["admin", "pm", "dev"],
            "visibility": self.visibility,
            "deprecated": self.deprecated,
            "default_visible": self.default_visible and not self.deprecated,
            "examples": list(self.examples),
            "output_profile": self.output_profile,
            "input_schema": self.input_schema,
        }


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        data["required"] = required
    return data


_DETAIL = {
    "type": "string",
    "enum": ["summary", "standard", "full"],
    "default": "summary",
    "description": "输出详细程度：summary 默认紧凑；full 返回完整正文与扩展属性",
}
_PROJECT_ID = {
    "type": "string",
    "description": "可选项目 ID；省略时使用 MCP Key 绑定项目，显式传入必须与绑定项目一致",
}


TOOL_SPECS: dict[str, ToolSpec] = {
    "get_project_info": ToolSpec(
        name="get_project_info",
        category="project",
        description=(
            "获取项目初始化上下文：项目画像摘要、技术栈、模块概览、知识统计、索引状态与仓库版本。"
            "适合编码 Agent 第一步了解项目。"
        ),
        scopes=("read",),
        examples=({"detail_level": "summary"},),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "detail_level": _DETAIL,
            }
        ),
    ),
    "get_project_cognition": ToolSpec(
        name="get_project_cognition",
        category="project",
        description=(
            "读取项目认知状态：画像/索引状态、七维度覆盖、attention、source revisions 与关键条目。"
            "level=summary 返回精简状态与 attention（指定 dimension 时附带该维度）；"
            "level=overview 返回维度计数与关键条目标题。"
        ),
        scopes=("read",),
        examples=(
            {"level": "summary"},
            {"level": "overview", "dimension": "governance"},
        ),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "level": {
                    "type": "string",
                    "enum": ["summary", "overview"],
                    "default": "summary",
                },
                "dimension": {
                    "type": "string",
                    "enum": [
                        "identity",
                        "domain",
                        "architecture",
                        "technology",
                        "data_integration",
                        "governance",
                        "runtime_evolution",
                    ],
                },
            }
        ),
    ),
    "get_module_context": ToolSpec(
        name="get_module_context",
        category="context",
        description=(
            "按模块名定位业务 ModuleProfile（默认排除 code_directory 代码目录），返回职责/边界/"
            "输入输出/关联需求/code_refs 解析后的 CodeModule 摘要/关联知识（限预算）；"
            "项目无 ModuleProfile 时快速返回 readiness 与代码模块词法兜底，不空跑语义检索。"
        ),
        scopes=("read",),
        examples=({"module": "auth"},),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "module": {"type": "string", "description": "业务模块名称"},
                "detail_level": _DETAIL,
            },
            required=["module"],
        ),
    ),
    "get_task_context": ToolSpec(
        name="get_task_context",
        category="context",
        description=(
            "按任务组装项目认知上下文：项目认知摘要 → 命中业务模块（含代码引用）→ 相关需求（含需求-代码关联）→ "
            "约束/决策/风险 → 设计意图/实现方案/踩坑 → CodeSnippet → 代码模块/依赖词法检索 → "
            "证据与 freshness；并行查询并按节点类型跳过空类型，返回 section_counts/omitted_sections/"
            "budget_used/retrieval_timing_ms/evidence_refs；无匹配项列入 unknown 列表。"
        ),
        scopes=("read",),
        examples=(
            {
                "task": "实现邮箱登录并评估认证模块影响",
                "files": ["auth.py"],
                "modules": ["auth"],
                "budget_tokens": 2000,
            },
            {"task": "限价助手影响分析", "fast_mode": True},
        ),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "task": {"type": "string", "description": "当前开发任务描述"},
                "files": {"type": "array", "items": {"type": "string"}},
                "modules": {"type": "array", "items": {"type": "string"}},
                "budget_tokens": {
                    "type": "integer",
                    "minimum": 256,
                    "maximum": 4096,
                    "description": (
                        "期望的上下文 token 预算（按 4 字符/token 折算），"
                        "受服务端 MCP_RESPONSE_BUDGET_CHARS 硬上限约束"
                    ),
                },
                "detail_level": _DETAIL,
                "fast_mode": {
                    "type": "boolean",
                    "default": False,
                    "description": "快速模式：仅检索需求与代码模块，跳过可选知识类型",
                },
                "link_limit": {
                    "type": "integer",
                    "default": 5,
                    "minimum": 1,
                    "maximum": 20,
                    "description": "需求/资产/代码模块/提交关联展开条目上限",
                },
            },
            required=["task"],
        ),
    ),
    "search_knowledge": ToolSpec(
        name="search_knowledge",
        category="search",
        description=(
            "统一检索项目知识/需求。使用 preset 选择 requirements/dev_assets/project_context/all；"
            "默认返回紧凑摘要，需要全文时传 detail_level=full（返回完整正文并区分 "
            "candidates_truncated/content_truncated/truncated）。"
        ),
        scopes=("read",),
        examples=(
            {"query": "登录令牌", "preset": "requirements", "top_k": 5},
            {"query": "认证实现", "preset": "dev_assets", "detail_level": "standard"},
        ),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "query": {"type": "string", "description": "检索关键词/问题"},
                "preset": {
                    "type": "string",
                    "enum": ["requirements", "dev_assets", "project_context", "all"],
                    "default": "all",
                },
                "node_types": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选，进一步限定知识类型（不能突破 preset 权限边界）",
                },
                "tags": {"type": "array", "items": {"type": "string"}},
                "freshness": {"type": "string", "description": "如 active/stale"},
                "include_history": {
                    "type": "boolean",
                    "default": False,
                    "description": "requirements preset 下是否包含历史/被替代版本",
                },
                "min_score": {
                    "type": "number",
                    "description": "最低 score 阈值：显式传入时过滤低于阈值的向量/全文命中（exact=1.0 豁免）；缺省时仅启用向量默认阈值",
                },
                "top_k": {"type": "integer", "default": 5, "minimum": 1, "maximum": 20},
                "detail_level": _DETAIL,
                "expand_links": {
                    "type": "boolean",
                    "default": True,
                    "description": "是否展开需求/资产/代码模块/提交的双向关联（只返回已确认与候选分组）",
                },
                "link_limit": {
                    "type": "integer",
                    "default": 5,
                    "minimum": 1,
                    "maximum": 20,
                    "description": "关联展开条目上限",
                },
            },
            required=["query"],
        ),
    ),
    "list_knowledge": ToolSpec(
        name="list_knowledge",
        category="search",
        description=(
            "精确枚举项目知识节点，支持类型/标签/状态/新鲜度/external_id/requirement_key 过滤与分页；"
            "不使用语义检索。"
        ),
        scopes=("read",),
        examples=({"node_type": "Requirement", "external_id": "REQ-001", "limit": 20},),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "node_type": {"type": "string"},
                "tags": {"type": "string", "description": "逗号分隔标签"},
                "external_id": {"type": "string"},
                "requirement_key": {"type": "string"},
                "status": {
                    "type": "string",
                    "default": "approved",
                    "description": "approved / archived / all（all=不按状态过滤）",
                },
                "freshness": {"type": "string"},
                "confidence_min": {"type": "number"},
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
                "offset": {"type": "integer", "default": 0, "minimum": 0},
                "detail_level": _DETAIL,
            }
        ),
    ),
    "search_requirements": ToolSpec(
        name="search_requirements",
        category="search",
        description="兼容入口：搜索项目需求投影。新调用方建议使用 search_knowledge(preset='requirements')。",
        scopes=("read",),
        deprecated=True,
        default_visible=False,
        examples=({"query": "邮箱登录", "limit": 10},),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 20},
            }
        ),
    ),
    "search_project_knowledge": ToolSpec(
        name="search_project_knowledge",
        category="search",
        description="兼容别名：等价于 search_knowledge。",
        scopes=("read",),
        deprecated=True,
        default_visible=False,
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "query": {"type": "string"},
                "knowledge_types": {"type": "array", "items": {"type": "string"}},
                "top_k": {"type": "integer", "default": 5, "minimum": 1, "maximum": 20},
            },
            required=["query"],
        ),
    ),
    "get_project_knowledge": ToolSpec(
        name="get_project_knowledge",
        category="search",
        description="兼容入口：按类型/主题获取项目知识。新调用方建议使用 search_knowledge(preset=...)。",
        scopes=("read",),
        deprecated=True,
        default_visible=False,
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "knowledge_types": {"type": "string", "description": "逗号分隔知识类型"},
                "topics": {"type": "string"},
            }
        ),
    ),
    "get_knowledge_context": ToolSpec(
        name="get_knowledge_context",
        category="context",
        description=(
            "获取知识节点及其关联上下文：返回中心节点摘要、按类型分组的邻居、关系类型与深度；"
            "需求节点同时聚合 RequirementCodeLink 关联的 CodeModule 条目（含 link_type/confidence/evidence）。"
            "query 匹配多个候选时返回待消歧列表，不静默随机展开。"
        ),
        scopes=("read",),
        examples=({"node_id": "<knowledge-node-id>", "depth": 1, "limit": 20},),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "node_id": {"type": "string"},
                "query": {"type": "string"},
                "seed_policy": {
                    "type": "string",
                    "enum": ["disambiguate", "top"],
                    "default": "disambiguate",
                },
                "depth": {"type": "integer", "default": 1, "minimum": 1, "maximum": 3},
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
                "edge_types": {"type": "array", "items": {"type": "string"}},
                "node_types": {"type": "array", "items": {"type": "string"}},
                "detail_level": _DETAIL,
            }
        ),
    ),
    "analyze_impact_scope": ToolSpec(
        name="analyze_impact_scope",
        category="impact",
        description=(
            "分析需求/知识/模块的影响范围，也支持仅传 files/changed_files 的真实代码变更模式。"
            "组合知识关系图、代码依赖图与需求-代码追踪关系，输出直接/间接代码与需求、低置信度关联"
            "（low_confidence_code，legacy chunk 链路单独归类）、潜在候选与证据分类；"
            "核心区段优先保留，summary 与最终响应一致并携带 omitted_sections/section_counts。"
        ),
        scopes=("read",),
        examples=(
            {"requirement_id": "<node-or-requirement-id>", "depth": 2, "limit": 50},
            {"changed_files": ["billing/limit_service.py", "billing/limit_rule.py"], "depth": 2},
        ),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "requirement_id": {"type": "string"},
                "node_id": {"type": "string"},
                "module": {"type": "string"},
                "query": {"type": "string"},
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "变更/引用文件路径（可单独作为影响分析输入）",
                },
                "changed_files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "变更文件列表别名，与 files 合并去重",
                },
                "depth": {"type": "integer", "default": 1, "minimum": 1, "maximum": 3},
                "limit": {"type": "integer", "default": 50, "minimum": 1, "maximum": 200},
                "detail_level": _DETAIL,
            }
        ),
    ),
    "propose_knowledge": ToolSpec(
        name="propose_knowledge",
        category="write",
        description=(
            "提交开发资产/知识候选（默认进入审批队列）。operation_id 必须幂等；"
            "单条模式需提供 entity_type/title/content，items 模式每项结构相同。"
            "常见实体必填属性（properties）：CodeSnippet 需 name/type/responsibility/file_path；"
            "顶层 file_path 会自动写入 properties.file_path，并自动生成 source.code_ref（line_range 会解析为 line_start/line_end）；"
            "source.evidence 支持字符串或对象数组，会自动规范化为 {kind, excerpt} 列表。"
            "支持 source 结构化证据链（code_ref/code_refs、doc_ref/doc_refs、evidence），"
            "items 模式下每项也可自带 source；返回 submission_id/batch_id 与 evidence_refs 便于后续查询。"
        ),
        scopes=("write",),
        examples=(
            {
                "operation_id": "auth-login-001",
                "entity_type": "CodeSnippet",
                "title": "登录令牌校验",
                "content": "...",
                "properties": {
                    "name": "verify_token",
                    "type": "function",
                    "responsibility": "...",
                    "file_path": "auth.py",
                },
                "file_path": "auth.py",
                "source": {
                    "code_ref": {
                        "source_id": "repo:<project_id>",
                        "repo_revision": "<commit-sha>",
                        "file_path": "auth.py",
                        "qualified_name": "verify_token",
                        "symbol_kind": "function",
                        "line_start": 10,
                        "line_end": 30,
                    },
                    "doc_refs": [
                        {
                            "raw_context_id": "<raw-context-uuid>",
                            "content_hash": "<document-sha256>",
                            "section_path": "2.1 登录流程",
                        }
                    ],
                    "evidence": [
                        {
                            "evidence_id": "ev-001",
                            "kind": "session_evidence",
                            "source_uri": "auth.py",
                            "excerpt": "关键证据摘要（<=500 字）",
                        }
                    ],
                },
            },
        ),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "operation_id": {"type": "string"},
                "entity_type": {"type": "string"},
                "title": {"type": "string"},
                "content": {"type": "string"},
                "properties": {"type": "object"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "items": {"type": "array", "items": {"type": "object"}},
                "git_commit": {"type": "string"},
                "file_path": {
                    "type": "string",
                    "description": "代码文件路径；会自动补入 properties.file_path 并生成 source.code_ref",
                },
                "line_range": {
                    "type": "string",
                    "description": "行号范围（如 10-30）；写入自动生成或已有 source.code_ref 的 line_start/line_end",
                },
                "branch": {"type": "string"},
                "requirement_id": {
                    "type": "string",
                    "description": "已有 Requirement 节点 ID；提供时为提交资产生成真实关系边候选",
                },
                "relation_type": {
                    "type": "string",
                    "description": "资产到 Requirement 的关系边类型，默认 relates_to（需符合注册表）",
                },
                "source": {
                    "type": "object",
                    "description": (
                        "结构化来源/证据链：可用 code_ref/code_refs、doc_ref/doc_refs、evidence；"
                        "items 内每项可用自己的 source 覆盖共享 source"
                    ),
                },
            },
            required=["operation_id"],
        ),
    ),
    "update_knowledge": ToolSpec(
        name="update_knowledge",
        category="write",
        description=(
            "提交已有知识节点的更新候选（需审批，不允许直接修改正式节点）。"
            "必须指定 expected_version 以做版本冲突检查；可附带 source 证据/引用，"
            "返回 submission_id/batch_id 供 get_submission 查询。"
        ),
        scopes=("write",),
        examples=(
            {
                "operation_id": "update-pitfall-001",
                "node_id": "<node-id>",
                "expected_version": 2,
                "properties_patch": {"solution": "新方案"},
                "source": {"evidence": [{"evidence_id": "ev-2", "kind": "test", "source_uri": "tests/test_x.py"}]},
            },
        ),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "node_id": {"type": "string"},
                "operation_id": {"type": "string"},
                "expected_version": {"type": "integer", "minimum": 1},
                "title": {"type": "string"},
                "content": {"type": "string"},
                "properties_patch": {"type": "object"},
                "tags_add": {"type": "array", "items": {"type": "string"}},
                "tags_remove": {"type": "array", "items": {"type": "string"}},
                "source": {"type": "object"},
            },
            required=["node_id", "operation_id"],
        ),
    ),
    "get_submission": ToolSpec(
        name="get_submission",
        category="approval",
        description=(
            "查询提交批次摘要/详情：支持 submission_id、batch_id 或 operation_id 定位，"
            "区分 SUBMISSION_NOT_FOUND 与权限错误。"
        ),
        scopes=("read",),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "submission_id": {"type": "string"},
                "batch_id": {"type": "string"},
                "operation_id": {"type": "string"},
                "detail_level": _DETAIL,
            },
        ),
    ),
    "get_knowledge_batch": ToolSpec(
        name="get_knowledge_batch",
        category="approval",
        description=(
            "查询单个知识审批批次状态、摘要与条目详情；detail_level=full 返回 item payload、"
            "source 摘要、diff、目标节点与已创建节点回执。"
        ),
        scopes=("read",),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "batch_id": {"type": "string"},
                "detail_level": _DETAIL,
            },
            required=["batch_id"],
        ),
    ),
    "verify_knowledge_node": ToolSpec(
        name="verify_knowledge_node",
        category="governance",
        description="人工验证知识节点（PM/Admin 治理能力，Dev 不可用）。",
        scopes=("write",),
        roles=frozenset({"pm", "admin"}),
        visibility="pm",
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "node_id": {"type": "string"},
                "note": {"type": "string"},
            },
            required=["node_id"],
        ),
    ),
    "review_knowledge_batch": ToolSpec(
        name="review_knowledge_batch",
        category="governance",
        description="审批知识批次（仅 admin 角色 + admin scope）。",
        scopes=("admin",),
        roles=frozenset({"admin"}),
        visibility="admin",
        input_schema=_schema(
            {
                "batch_id": {"type": "string"},
                "action": {"type": "string", "enum": ["approve", "reject"]},
                "review_comment": {"type": "string"},
            },
            required=["batch_id", "action"],
        ),
    ),
    "list_sessions": ToolSpec(
        name="list_sessions",
        category="runtime",
        description="列出当前 Key 绑定项目的 v1.3 分析 Session 摘要（签名 principal 转发领域 API）。",
        scopes=("read",),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "status": {"type": "string"},
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
            }
        ),
    ),
    "get_session_detail": ToolSpec(
        name="get_session_detail",
        category="runtime",
        description="获取 v1.3 分析 Session 详情/状态摘要（含 Run/Artifact/Finalization，校验项目归属）。",
        scopes=("read",),
        input_schema=_schema(
            {
                "session_id": {"type": "string"},
                "detail_level": _DETAIL,
            },
            required=["session_id"],
        ),
    ),
    "get_evidence": ToolSpec(
        name="get_evidence",
        category="runtime",
        description="分页获取分析 Session 证据列表（evidence_id 契约，校验项目归属）。",
        scopes=("read",),
        input_schema=_schema(
            {
                "session_id": {"type": "string"},
                "evidence_type": {"type": "string"},
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
                "offset": {"type": "integer", "default": 0, "minimum": 0},
                "detail_level": _DETAIL,
            },
            required=["session_id"],
        ),
    ),
    "read_report": ToolSpec(
        name="read_report",
        category="runtime",
        description="读取 Session 最新 REPORT Artifact 的当前 Revision（Markdown+Frontmatter/质量状态）；默认摘要，full 返回正文。",
        scopes=("read",),
        input_schema=_schema(
            {
                "session_id": {"type": "string"},
                "detail_level": _DETAIL,
            },
            required=["session_id"],
        ),
    ),
}


def get_tool_spec(name: str) -> ToolSpec | None:
    return TOOL_SPECS.get(name)


def get_tool_catalog() -> list[dict[str, Any]]:
    categories = {
        "project": 0,
        "search": 1,
        "context": 2,
        "impact": 3,
        "write": 4,
        "approval": 5,
        "runtime": 6,
        "governance": 7,
    }
    specs = sorted(
        TOOL_SPECS.values(),
        key=lambda s: (categories.get(s.category, 99), s.deprecated, s.name),
    )
    return [spec.to_catalog_dict() for spec in specs]
