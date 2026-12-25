"""认知质量审计读模型测试。"""

from __future__ import annotations

import uuid

from reqradar.kernel.models import CodeDependency, CodeModule, ProjectSource, RequirementCodeLink
from services.api import cognition_audit


async def test_build_cognition_audit_reports_checks(runtime_pg, seed_project, monkeypatch):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="audit-test")
    pid = uuid.UUID(project_id)
    module_id = uuid.uuid4()
    target_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            ProjectSource(
                project_id=pid,
                source_key="repo",
                source_type="git",
                location="https://example.invalid/repo.git",
                is_active=True,
            )
        )
        session.add(
            CodeModule(
                id=module_id,
                project_id=pid,
                module_type="module",
                qualified_name="app.service",
                short_name="service",
                file_path="repo/app/service.py",
                line_start=1,
            )
        )
        session.add(
            CodeModule(
                id=target_id,
                project_id=pid,
                module_type="function",
                qualified_name="app.service.run",
                short_name="run",
                file_path="repo/app/service.py",
                line_start=2,
            )
        )
        await session.flush()
        session.add(
            CodeDependency(
                project_id=pid,
                source_module_id=module_id,
                target_module_id=target_id,
                dep_type="call",
            )
        )
        session.add(
            RequirementCodeLink(
                project_id=pid,
                requirement_node_id=uuid.uuid4(),
                requirement_key="R-1:v1",
                code_module_id=module_id,
                link_type="annotation",
                confidence=0.7,
            )
        )
        await session.commit()

    async def fake_stats(user, project_id):
        return {
            "total": 3,
            "approved": 3,
            "by_type": {"Requirement": 1, "Constraint": 2},
            "by_freshness": {"active": 3},
            "by_trust": {"sourced": 1, "needs_review": 1, "candidate": 1},
            "pending_reviews": 0,
        }

    monkeypatch.setattr(cognition_audit.knowledge_proxy, "project_knowledge_stats", fake_stats)
    async with factory() as session:
        report = await cognition_audit.build_cognition_audit(
            session, {"user_id": str(uuid.uuid4())}, project_id
        )
    checks = {c["key"]: c["status"] for c in report["checks"]}
    assert checks["sources_configured"] == "pass"
    assert checks["code_indexed"] == "pass"
    assert checks["code_dependencies"] == "pass"
    assert checks["requirement_code_links"] == "pass"
    assert report["code"]["code_modules"] == 2
    assert report["knowledge"]["needs_review"] == 1
    assert report["knowledge"]["sourced_or_verified_ratio"] == round(1 / 3, 4)
    assert report["failed_checks"] == []
