"""PrincipalContext 与 AuthorizationPolicy。

PrincipalContext 由可信调用方（api-service / cognitive-rt / integration-service /
auth-service）在完成外部 JWT / MCP Key 鉴权后构造，经服务级凭据签名后传递给
knowledge-service；knowledge-service 独立校验项目范围、角色与读写权限，不依赖
上游已鉴权。

角色语义：
- admin：项目全量可见（project_scope=None 表示全部项目），可写/可审/可治理；
- pm：仅 project_scope 内项目，可提交需求/知识候选、可审批；
- dev：仅 project_scope 内项目，可提交开发资产/更新节点/提交知识候选；
- viewer：只读（即使 read_only=False 也强制只读）；
- service：内部服务主体（如需求投影同步），仅 project_scope 内、有限写入操作。
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from reqradar.knowledge_svc.errors import ForbiddenError, UnauthorizedError

Role = Literal["admin", "pm", "dev", "viewer", "service"]
KNOWN_ROLES: frozenset[str] = frozenset({"admin", "pm", "dev", "viewer", "service"})

# 各角色允许提交的 batch_type
_ROLE_BATCH_TYPES: dict[str, frozenset[str]] = {
    "admin": frozenset(
        {
            "publish_requirement",
            "submit_dev_artifacts",
            "update_requirement_relations",
            "update_node",
            "bind_requirement",
            "generate_rule_edges",
            "submit_knowledge",
            "sync_requirement",
            "profile_rebuild",
        }
    ),
    "pm": frozenset(
        {
            "publish_requirement",
            "update_requirement_relations",
            "update_node",
            "generate_rule_edges",
            "submit_knowledge",
            "sync_requirement",
            "profile_rebuild",
        }
    ),
    "dev": frozenset(
        {
            "submit_dev_artifacts",
            "update_requirement_relations",
            "update_node",
            "submit_knowledge",
        }
    ),
    "service": frozenset(
        {
            "submit_knowledge",
            "sync_requirement",
            "update_node",
        }
    ),
    "viewer": frozenset(),
}

# 各角色允许提交的新建节点类型（None 表示不限制）
_ROLE_NODE_TYPES: dict[str, frozenset[str] | None] = {
    "admin": None,
    "pm": None,
    "dev": frozenset(
        {
            "CodeSnippet",
            "Solution",
            "DesignIntent",
            "Pitfall",
            "Decision",
            "Incident",
            "Risk",
            "Glossary",
            "Requirement",
            "ModuleProfile",
        }
    ),
    "service": frozenset({"Requirement"}),
    "viewer": frozenset(),
}

# service 角色提交通用知识候选时允许的节点类型（不含 ProjectProfile 治理画像）
_SERVICE_SUBMIT_KNOWLEDGE_TYPES: frozenset[str] = frozenset(
    {
        "Requirement",
        "CodeSnippet",
        "Solution",
        "DesignIntent",
        "Decision",
        "Pitfall",
        "ModuleProfile",
        "Constraint",
        "Glossary",
        "Risk",
        "Incident",
    }
)

REVIEW_ROLES: frozenset[str] = frozenset({"admin", "pm"})
MANAGE_ROLES: frozenset[str] = frozenset({"admin", "pm"})


@dataclass(frozen=True)
class PrincipalContext:
    """可信调用方生成、knowledge-service 校验后的调用者身份上下文。"""

    actor_id: str
    role: str
    project_scope: frozenset[uuid.UUID] | None = field(default_factory=frozenset)
    read_only: bool = False
    lax_mode: bool = False
    display_name: str | None = None
    caller_service: str = ""
    key_id: str | None = None
    request_id: str | None = None

    def __post_init__(self) -> None:
        if not self.actor_id or not str(self.actor_id).strip():
            raise UnauthorizedError("PrincipalContext 缺少 actor_id")
        if self.role not in KNOWN_ROLES:
            raise UnauthorizedError(f"未知角色: {self.role}")
        if self.project_scope is not None and not isinstance(self.project_scope, frozenset):
            object.__setattr__(self, "project_scope", frozenset(self.project_scope))

    @property
    def effective_read_only(self) -> bool:
        return self.read_only or self.role == "viewer"

    def has_project_access(self, project_id: uuid.UUID) -> bool:
        """项目可见性：admin 且 scope=None 可见全部；其余必须显式在 scope 内。"""
        if self.role == "admin" and self.project_scope is None:
            return True
        if self.project_scope is None:
            return False
        return project_id in self.project_scope


class AuthorizationPolicy:
    """knowledge-service 独立执行的权限策略（集中规则，不散落路由）。"""

    def require_project_view(self, principal: PrincipalContext, project_id: uuid.UUID) -> None:
        if not principal.has_project_access(project_id):
            raise ForbiddenError(
                "无权访问该项目知识",
                code="PROJECT_FORBIDDEN",
                details={"project_id": str(project_id)},
            )

    def can_view(self, principal: PrincipalContext, project_id: uuid.UUID) -> bool:
        return principal.has_project_access(project_id)

    def require_write(self, principal: PrincipalContext, project_id: uuid.UUID) -> None:
        self.require_project_view(principal, project_id)
        if principal.effective_read_only:
            raise ForbiddenError(
                "当前主体为只读，禁止写入",
                code="READ_ONLY_FORBIDDEN",
                details={"project_id": str(project_id)},
            )

    def _allowed_node_types_for(
        self, principal: PrincipalContext, batch_type: str
    ) -> frozenset[str] | None:
        if principal.role == "service" and batch_type == "submit_knowledge":
            return _SERVICE_SUBMIT_KNOWLEDGE_TYPES
        return _ROLE_NODE_TYPES.get(principal.role)

    def can_submit(
        self,
        principal: PrincipalContext,
        project_id: uuid.UUID,
        batch_type: str,
        node_types: Iterable[str] = (),
    ) -> bool:
        if not principal.has_project_access(project_id):
            return False
        if principal.effective_read_only:
            return False
        allowed = _ROLE_BATCH_TYPES.get(principal.role, frozenset())
        if batch_type not in allowed:
            return False
        allowed_types = self._allowed_node_types_for(principal, batch_type)
        if allowed_types is not None:
            for node_type in node_types:
                if node_type not in allowed_types:
                    return False
        return True

    def require_submit(
        self,
        principal: PrincipalContext,
        project_id: uuid.UUID,
        batch_type: str,
        node_types: Iterable[str] = (),
    ) -> None:
        self.require_project_view(principal, project_id)
        if principal.effective_read_only:
            raise ForbiddenError("当前主体为只读，禁止提交候选", code="READ_ONLY_FORBIDDEN")
        allowed_batch_types = _ROLE_BATCH_TYPES.get(principal.role, frozenset())
        if batch_type not in allowed_batch_types:
            raise ForbiddenError(
                f"角色 {principal.role} 无权提交批次类型 {batch_type}",
                code="SUBMIT_FORBIDDEN",
                details={"batch_type": batch_type, "role": principal.role},
            )
        allowed_types = self._allowed_node_types_for(principal, batch_type)
        if allowed_types is not None:
            rejected = list(
                dict.fromkeys(node_type for node_type in node_types if node_type not in allowed_types)
            )
            if rejected:
                raise ForbiddenError(
                    f"角色 {principal.role} 无权在批次 {batch_type} 中提交节点类型: "
                    f"{', '.join(rejected)}",
                    code="SUBMIT_FORBIDDEN",
                    details={
                        "batch_type": batch_type,
                        "role": principal.role,
                        "rejected_node_types": rejected,
                        "allowed_node_types": sorted(allowed_types),
                    },
                )

    def require_review(self, principal: PrincipalContext, project_id: uuid.UUID) -> None:
        self.require_project_view(principal, project_id)
        if principal.effective_read_only or principal.role not in REVIEW_ROLES:
            raise ForbiddenError(
                "当前主体无权审批",
                code="REVIEW_FORBIDDEN",
                details={"role": principal.role},
            )

    def can_review(self, principal: PrincipalContext, project_id: uuid.UUID) -> bool:
        return (
            principal.has_project_access(project_id)
            and not principal.effective_read_only
            and principal.role in REVIEW_ROLES
        )

    def require_manage(self, principal: PrincipalContext, project_id: uuid.UUID) -> None:
        self.require_project_view(principal, project_id)
        if principal.effective_read_only or principal.role not in MANAGE_ROLES:
            raise ForbiddenError(
                "当前主体无权执行知识治理操作",
                code="MANAGE_FORBIDDEN",
                details={"role": principal.role},
            )

    def can_manage(self, principal: PrincipalContext, project_id: uuid.UUID) -> bool:
        return (
            principal.has_project_access(project_id)
            and not principal.effective_read_only
            and principal.role in MANAGE_ROLES
        )

    def require_any_project(self, principal: PrincipalContext) -> None:
        """需要至少一个可访问项目（用于列表/统计类接口）。"""
        if principal.project_scope is None and principal.role == "admin":
            return
        if not principal.project_scope:
            raise ForbiddenError("当前主体无任何项目权限", code="NO_PROJECT_SCOPE")


DEFAULT_POLICY = AuthorizationPolicy()
