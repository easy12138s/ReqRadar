"""BFF 项目级授权辅助：基于 project_members / owner_id 的统一资源访问校验。

安全边界：
- 全局 admin（is_superuser / role=admin）可见全部项目；
- 普通用户只能访问 `project_scope` 内项目（由 get_current_user 查询真实成员关系注入）；
- 不允许把请求参数中的 project_id 直接当作 Principal scope（AUDIT-001）。
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

MANAGE_ROLES: frozenset[str] = frozenset({"owner", "admin", "pm"})
WRITE_ROLES: frozenset[str] = frozenset({"owner", "admin", "pm", "dev"})
VALID_MEMBER_ROLES: frozenset[str] = frozenset({"owner", "admin", "pm", "dev", "viewer"})


def is_admin_user(user: dict[str, Any] | None) -> bool:
    if not isinstance(user, dict):
        return False
    return bool(user.get("is_superuser")) or str(user.get("role") or "").lower() == "admin"


def _normalize_role(role: Any) -> str:
    value = str(role or "pm").strip().lower()
    if value in {"owner", "admin", "pm", "dev", "viewer"}:
        return value
    if value in {"member", "user"}:
        return "pm"
    return "pm"


def user_project_roles(user: dict[str, Any] | None) -> dict[str, str]:
    """返回 project_id -> 项目角色映射（admin 返回空字典并由 is_admin_user 短路）。"""
    if not isinstance(user, dict):
        return {}
    roles_raw = user.get("project_roles")
    roles: dict[str, str] = {}
    if isinstance(roles_raw, dict):
        roles = {str(k): _normalize_role(v) for k, v in roles_raw.items()}
    scope = user.get("project_scope")
    if isinstance(scope, (list, tuple, set, frozenset)):
        for pid in scope:
            roles.setdefault(str(pid), "pm")
    return roles


def project_role(user: dict[str, Any] | None, project_id: str | uuid.UUID) -> str | None:
    if is_admin_user(user):
        return "admin"
    roles = user_project_roles(user)
    return roles.get(str(project_id))


def require_project_access(
    user: dict[str, Any],
    project_id: str | uuid.UUID,
    *,
    write: bool = False,
    manage: bool = False,
    admin: bool = False,
    action: str = "访问",
) -> str:
    """校验用户对目标项目的访问级别；失败抛 403（不暴露项目是否存在）。"""
    if admin:
        if not is_admin_user(user):
            raise HTTPException(
                status_code=403,
                detail={"error": {"code": "FORBIDDEN", "message": "仅管理员可执行该操作"}},
            )
        return "admin"
    if is_admin_user(user):
        return "admin"
    role = project_role(user, project_id)
    if role is None:
        raise HTTPException(
            status_code=403,
            detail={
                "error": {
                    "code": "PROJECT_FORBIDDEN",
                    "message": f"无权{action}该项目",
                    "details": {"project_id": str(project_id)},
                }
            },
        )
    if manage and role not in MANAGE_ROLES:
        raise HTTPException(
            status_code=403,
            detail={"error": {"code": "PROJECT_FORBIDDEN", "message": f"当前项目角色无权{action}"}},
        )
    if write and role not in WRITE_ROLES:
        raise HTTPException(
            status_code=403,
            detail={
                "error": {"code": "PROJECT_FORBIDDEN", "message": f"当前项目角色只读，无权{action}"}
            },
        )
    return role


def knowledge_role_for_project(user: dict[str, Any], project_id: str | uuid.UUID) -> str:
    """将 ReqRadar 项目角色映射为 knowledge-service Principal 角色。"""
    if is_admin_user(user):
        return "admin"
    role = project_role(user, project_id)
    if role is None:
        raise HTTPException(
            status_code=403,
            detail={
                "error": {
                    "code": "PROJECT_FORBIDDEN",
                    "message": "无权访问该项目",
                    "details": {"project_id": str(project_id)},
                }
            },
        )
    if role in {"owner", "admin", "pm"}:
        return "pm"
    if role == "viewer":
        return "viewer"
    return "dev"


def allowed_project_ids(user: dict[str, Any]) -> set[str] | None:
    """返回可访问项目 ID 集合；全局 admin 返回 None 表示不受限。"""
    if is_admin_user(user):
        return None
    return set(user_project_roles(user).keys())


async def load_project_roles_for_user(
    session: AsyncSession, user: dict[str, Any]
) -> dict[str, str]:
    """从 projects.owner_id + project_members 查询用户真实可访问项目与角色。"""
    if is_admin_user(user):
        return {}
    try:
        uid = uuid.UUID(str(user.get("user_id") or ""))
    except (ValueError, TypeError):
        return {}
    from reqradar.kernel.models import Project, ProjectMember

    rows = (
        await session.execute(
            select(Project.id, Project.owner_id, ProjectMember.role)
            .select_from(Project)
            .outerjoin(
                ProjectMember,
                and_(
                    ProjectMember.project_id == Project.id,
                    ProjectMember.user_id == uid,
                ),
            )
            .where(
                Project.is_active == True,  # noqa: E712
                or_(Project.owner_id == uid, ProjectMember.id.isnot(None)),
            )
        )
    ).all()
    roles: dict[str, str] = {}
    for project_id, owner_id, member_role in rows:
        pid = str(project_id)
        if owner_id is not None and str(owner_id) == str(uid):
            roles[pid] = "owner"
        elif member_role:
            roles[pid] = _normalize_role(member_role)
    return roles


async def attach_project_scope(session: AsyncSession, user: dict[str, Any]) -> dict[str, Any]:
    """把真实项目成员关系写入 user dict（project_scope / project_roles）。"""
    if is_admin_user(user):
        user["project_scope"] = None
        user["project_roles"] = None
        return user
    roles = await load_project_roles_for_user(session, user)
    user["project_roles"] = roles
    user["project_scope"] = sorted(roles.keys())
    return user
