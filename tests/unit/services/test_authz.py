"""项目级授权 authz 单元测试。"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from services.api import authz


def test_admin_and_project_role_resolution():
    pid = str(uuid.uuid4())
    admin = {"user_id": "a", "role": "admin", "is_superuser": True}
    assert authz.is_admin_user(admin)
    assert authz.require_project_access(admin, pid, manage=True) == "admin"
    assert authz.allowed_project_ids(admin) is None

    user = {
        "user_id": "u1",
        "role": "user",
        "project_scope": [pid],
        "project_roles": {pid: "dev"},
    }
    assert authz.allowed_project_ids(user) == {pid}
    assert authz.knowledge_role_for_project(user, pid) == "dev"
    assert authz.require_project_access(user, pid, write=True) == "dev"
    with pytest.raises(HTTPException) as exc:
        authz.require_project_access(user, pid, manage=True)
    assert exc.value.status_code == 403


def test_project_role_capability_matrix():
    pid = str(uuid.uuid4())
    expected = {
        "owner": (True, True, True, "pm"),
        "admin": (True, True, True, "pm"),
        "pm": (True, True, True, "pm"),
        "dev": (True, False, False, "dev"),
        "viewer": (False, False, False, "viewer"),
    }
    for role, (write_ok, manage_ok, review_ok, knowledge_role) in expected.items():
        user = {
            "user_id": f"u-{role}",
            "role": "user",
            "project_scope": [pid],
            "project_roles": {pid: role},
        }
        assert authz.require_project_access(user, pid) == role
        assert authz.knowledge_role_for_project(user, pid) == knowledge_role
        if write_ok:
            assert authz.require_project_access(user, pid, write=True) == role
        else:
            with pytest.raises(HTTPException) as exc:
                authz.require_project_access(user, pid, write=True)
            assert exc.value.status_code == 403
        if manage_ok:
            assert authz.require_project_access(user, pid, manage=True) == role
        else:
            with pytest.raises(HTTPException) as exc:
                authz.require_project_access(user, pid, manage=True)
            assert exc.value.status_code == 403
        assert review_ok == (role in authz.MANAGE_ROLES)


def test_unowned_project_and_viewer_denied():
    pid = str(uuid.uuid4())
    other = str(uuid.uuid4())
    viewer = {
        "user_id": "u1",
        "role": "user",
        "project_scope": [pid],
        "project_roles": {pid: "viewer"},
    }
    with pytest.raises(HTTPException) as exc:
        authz.require_project_access(viewer, other)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        authz.require_project_access(viewer, pid, write=True)
    assert exc.value.status_code == 403
    assert authz.knowledge_role_for_project(viewer, pid) == "viewer"
    # 未携带 scope 的普通用户必须默认无权限（fail-closed）
    bare = {"user_id": "u2", "role": "user"}
    with pytest.raises(HTTPException):
        authz.require_project_access(bare, pid)


@pytest.mark.asyncio
async def test_attach_project_scope_from_database(runtime_pg):
    from reqradar.kernel.models import Project, ProjectMember, User

    factory = runtime_pg["async_factory"]
    owner_id = uuid.uuid4()
    member_id = uuid.uuid4()
    outsider_id = uuid.uuid4()
    project_id = uuid.uuid4()
    async with factory() as session:
        session.add_all(
            [
                User(
                    id=owner_id,
                    username=f"owner-{owner_id.hex[:6]}",
                    email=f"{owner_id.hex[:6]}@example.com",
                    hashed_password="!",
                ),
                User(
                    id=member_id,
                    username=f"member-{member_id.hex[:6]}",
                    email=f"{member_id.hex[:6]}@example.com",
                    hashed_password="!",
                ),
                User(
                    id=outsider_id,
                    username=f"outsider-{outsider_id.hex[:6]}",
                    email=f"{outsider_id.hex[:6]}@example.com",
                    hashed_password="!",
                ),
                Project(
                    id=project_id,
                    name=f"authz-{project_id.hex[:6]}",
                    owner_id=owner_id,
                    source_type="empty",
                    status="ready",
                ),
            ]
        )
        await session.flush()
        session.add(ProjectMember(project_id=project_id, user_id=member_id, role="dev"))
        await session.commit()

        owner_user = {"user_id": str(owner_id), "role": "user"}
        await authz.attach_project_scope(session, owner_user)
        assert owner_user["project_roles"][str(project_id)] == "owner"
        assert str(project_id) in owner_user["project_scope"]

        member_user = {"user_id": str(member_id), "role": "user"}
        await authz.attach_project_scope(session, member_user)
        assert member_user["project_roles"][str(project_id)] == "dev"

        outsider = {"user_id": str(outsider_id), "role": "user"}
        await authz.attach_project_scope(session, outsider)
        assert outsider["project_scope"] == []
