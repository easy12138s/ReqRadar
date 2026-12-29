"""PrincipalContext / AuthorizationPolicy 单元测试。"""

from __future__ import annotations

import uuid

import pytest

from reqradar.knowledge_svc.application.principal import (
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.errors import ForbiddenError, UnauthorizedError

POLICY = AuthorizationPolicy()


def _principal(role: str, scope=None, **kwargs) -> PrincipalContext:
    return PrincipalContext(
        actor_id="user-1",
        role=role,
        project_scope=None if scope is None else frozenset(scope),
        **kwargs,
    )


def test_unknown_role_rejected():
    with pytest.raises(UnauthorizedError):
        PrincipalContext(actor_id="u", role="root")


def test_empty_actor_rejected():
    with pytest.raises(UnauthorizedError):
        PrincipalContext(actor_id="  ", role="admin")


def test_project_visibility_scoped():
    p1, p2 = uuid.uuid4(), uuid.uuid4()
    pm = _principal("pm", [p1])
    assert pm.has_project_access(p1)
    assert not pm.has_project_access(p2)
    with pytest.raises(ForbiddenError) as exc:
        POLICY.require_project_view(pm, p2)
    assert exc.value.code == "PROJECT_FORBIDDEN"


def test_admin_with_none_scope_sees_all_projects():
    admin = _principal("admin", None)
    assert admin.has_project_access(uuid.uuid4())
    POLICY.require_any_project(admin)


def test_non_admin_none_scope_has_no_access():
    pm = PrincipalContext(actor_id="u", role="pm", project_scope=None)
    assert not pm.has_project_access(uuid.uuid4())


def test_readonly_and_viewer_cannot_write_or_review():
    pid = uuid.uuid4()
    viewer = _principal("viewer", [pid])
    readonly_pm = _principal("pm", [pid], read_only=True)
    for principal in (viewer, readonly_pm):
        with pytest.raises(ForbiddenError):
            POLICY.require_write(principal, pid)
        with pytest.raises(ForbiddenError):
            POLICY.require_submit(principal, pid, "submit_knowledge")
        with pytest.raises(ForbiddenError):
            POLICY.require_review(principal, pid)
    assert not POLICY.can_submit(viewer, pid, "submit_knowledge")


def test_role_batch_type_rules():
    pid = uuid.uuid4()
    pm = _principal("pm", [pid])
    dev = _principal("dev", [pid])
    admin = _principal("admin", [pid])
    viewer = _principal("viewer", [pid])
    assert POLICY.can_submit(pm, pid, "submit_knowledge")
    assert not POLICY.can_submit(pm, pid, "submit_dev_artifacts")
    assert POLICY.can_submit(dev, pid, "submit_dev_artifacts")
    assert not POLICY.can_submit(dev, pid, "publish_requirement")
    assert POLICY.can_submit(admin, pid, "profile_rebuild")
    assert POLICY.can_submit(pm, pid, "profile_rebuild")
    assert not POLICY.can_submit(dev, pid, "profile_rebuild")
    assert not POLICY.can_submit(viewer, pid, "profile_rebuild")
    # 跨项目不可提交
    assert not POLICY.can_submit(pm, uuid.uuid4(), "submit_knowledge")


def test_role_node_type_rules():
    pid = uuid.uuid4()
    dev = _principal("dev", [pid])
    assert POLICY.can_submit(dev, pid, "submit_knowledge", ["CodeSnippet"])
    assert POLICY.can_submit(dev, pid, "submit_knowledge", ["ModuleProfile"])
    assert not POLICY.can_submit(dev, pid, "submit_knowledge", ["ProjectProfile"])
    service = _principal("service", [pid])
    assert POLICY.can_submit(service, pid, "sync_requirement", ["Requirement"])
    assert not POLICY.can_submit(service, pid, "sync_requirement", ["CodeSnippet"])
    assert POLICY.can_submit(service, pid, "submit_knowledge", ["Glossary", "Risk"])
    assert not POLICY.can_submit(service, pid, "submit_knowledge", ["ProjectProfile"])


def test_require_submit_reports_rejected_node_types():
    pid = uuid.uuid4()
    dev = _principal("dev", [pid])
    with pytest.raises(ForbiddenError) as exc:
        POLICY.require_submit(dev, pid, "submit_dev_artifacts", ["Constraint", "Glossary"])
    assert exc.value.code == "SUBMIT_FORBIDDEN"
    assert "Constraint" in str(exc.value)
    assert "submit_dev_artifacts" in str(exc.value)
    assert exc.value.details["rejected_node_types"] == ["Constraint"]
    assert "Glossary" in exc.value.details["allowed_node_types"]

    with pytest.raises(ForbiddenError) as batch_exc:
        POLICY.require_submit(dev, pid, "profile_rebuild")
    assert "批次类型 profile_rebuild" in str(batch_exc.value)
    assert "rejected_node_types" not in (batch_exc.value.details or {})


def test_review_only_admin_or_pm():
    pid = uuid.uuid4()
    assert POLICY.can_review(_principal("admin", [pid]), pid)
    assert POLICY.can_review(_principal("pm", [pid]), pid)
    assert not POLICY.can_review(_principal("dev", [pid]), pid)
    with pytest.raises(ForbiddenError):
        POLICY.require_review(_principal("dev", [pid]), pid)
