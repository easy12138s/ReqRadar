"""新模型 requirement_node 关联读取链路测试（不依赖 chunks）。"""

from __future__ import annotations

import uuid

from reqradar.kernel.models import CodeModule, RequirementCodeLink
from services.integration.mcp_project_data import read_code_impact


async def test_read_code_impact_uses_requirement_node_links(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="impact-links")
    pid = uuid.UUID(project_id)
    req_id = uuid.uuid4()
    module_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            CodeModule(
                id=module_id,
                project_id=pid,
                module_type="class",
                qualified_name="views.ChargeViewSet",
                short_name="ChargeViewSet",
                file_path="his-back-outpatient-service/application/charge/views.py",
                line_start=10,
            )
        )
        session.add(
            RequirementCodeLink(
                project_id=pid,
                requirement_node_id=req_id,
                requirement_key="v2.20-医保三期/01-收费:v1",
                code_module_id=module_id,
                link_type="rule_match",
                confidence=0.9,
                evidence="ModuleProfile related_requirements 命中",
                evidence_json={"signal": "module_profile_related_requirements"},
                rule_version="links-v1",
            )
        )
        await session.commit()

    result = read_code_impact(
        sync_factory,
        project_id,
        file_paths=[],
        requirement_identifiers=[str(req_id)],
        depth=1,
        limit=50,
    )
    assert len(result["direct"]) == 1
    item = result["direct"][0]
    assert item["code_module_id"] == str(module_id)
    assert item["classification"] == "confirmed"
    assert item["requirement_node_id"] == str(req_id)
    assert item["requirement_key"] == "v2.20-医保三期/01-收费:v1"
    assert item["evidence_detail"]["signal"] == "module_profile_related_requirements"

    # 低置信词面关联不能伪装 confirmed
    async with factory() as session:
        link = (
            await session.execute(
                RequirementCodeLink.__table__.select().where(
                    RequirementCodeLink.code_module_id == module_id
                )
            )
        ).first()
        assert link is not None
        row = await session.get(RequirementCodeLink, link.id)
        row.confidence = 0.55
        await session.commit()
    result_low = read_code_impact(
        sync_factory,
        project_id,
        file_paths=[],
        requirement_identifiers=[str(req_id)],
        depth=1,
        limit=50,
    )
    assert result_low["direct"][0]["classification"] == "candidate"
