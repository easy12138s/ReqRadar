"""新模型 requirement_node 关联读取链路测试（不依赖 chunks）。"""

from __future__ import annotations

import uuid

from reqradar.kernel.models import Chunk, CodeDependency, CodeModule, RequirementCodeLink
from services.integration.mcp_project_data import (
    extract_code_search_terms,
    read_code_impact,
    read_code_modules_by_prefixes,
    read_requirement_code_context,
    read_requirement_links_for_modules,
    search_code_modules,
)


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
                file_path="outpatient-service/application/charge/views.py",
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
    # 规则匹配只产生候选，不再作为已确认关联
    assert item["classification"] == "candidate"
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


async def test_read_code_modules_by_prefixes_matches_prefixed_file_paths(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="module-prefix")
    pid = uuid.UUID(project_id)
    async with factory() as session:
        session.add(
            CodeModule(
                project_id=pid,
                module_type="class",
                qualified_name="views.ChargeViewSet",
                short_name="ChargeViewSet",
                file_path="outpatient-service/application/charge/views.py",
                line_start=1,
                line_end=20,
            )
        )
        await session.commit()
    result = read_code_modules_by_prefixes(
        sync_factory, project_id, ["application/charge"], limit=10
    )
    assert result["total"] == 1
    assert result["items"][0]["short_name"] == "ChargeViewSet"


def test_extract_code_search_terms_prefers_ascii_and_cjk_ngrams():
    terms = extract_code_search_terms("医保限价助手 LimitPriceService 3505 规则")
    assert "LimitPriceService" in terms
    assert "3505" in terms
    assert any("限价" in term for term in terms)
    assert len(terms) <= 22


async def test_search_code_modules_returns_ranked_modules_and_dependencies(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="code-search")
    pid = uuid.UUID(project_id)
    service_id = uuid.uuid4()
    view_id = uuid.uuid4()
    async with factory() as session:
        session.add_all(
            [
                CodeModule(
                    id=service_id,
                    project_id=pid,
                    module_type="class",
                    qualified_name="billing.LimitPriceService",
                    short_name="LimitPriceService",
                    file_path="outpatient-service/billing/limit_service.py",
                    line_start=1,
                    line_end=80,
                    signature="class LimitPriceService",
                    docstring="医保限价助手：按机构规则计算挂网价与医保限价减免",
                ),
                CodeModule(
                    id=view_id,
                    project_id=pid,
                    module_type="class",
                    qualified_name="billing.ChargeViewSet",
                    short_name="ChargeViewSet",
                    file_path="outpatient-service/billing/views.py",
                    line_start=10,
                    line_end=60,
                    signature="class ChargeViewSet",
                    docstring="门诊收费与退费",
                ),
                CodeModule(
                    id=uuid.uuid4(),
                    project_id=pid,
                    module_type="function",
                    qualified_name="unrelated.helper",
                    short_name="helper",
                    file_path="other/helper.py",
                    line_start=1,
                    line_end=5,
                    signature="def helper()",
                    docstring="无关模块",
                ),
            ]
        )
        await session.flush()
        session.add(
            CodeDependency(
                project_id=pid,
                source_module_id=view_id,
                target_module_id=service_id,
                dep_type="call",
                confidence=0.8,
                evidence={},
            )
        )
        await session.commit()

    result = search_code_modules(
        sync_factory, project_id, "医保限价助手 LimitPriceService", limit=5
    )
    assert result["items"]
    first = result["items"][0]
    assert first["short_name"] == "LimitPriceService"
    assert first["file_path"].endswith("limit_service.py")
    assert any(
        dep["direction"] == "incoming" and dep["qualified_name"] == "billing.ChargeViewSet"
        for dep in first.get("dependencies", [])
    )
    assert all(item["short_name"] != "helper" for item in result["items"])


async def test_search_code_modules_escapes_wildcards_isolates_projects_and_skips_stale(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="code-search-escape")
    other_project_id = await seed_project(factory, name="code-search-other")
    pid = uuid.UUID(project_id)
    other_pid = uuid.UUID(other_project_id)
    target_id = uuid.uuid4()
    stale_id = uuid.uuid4()
    wildcard_id = uuid.uuid4()
    other_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            CodeModule(
                id=target_id,
                project_id=pid,
                module_type="class",
                qualified_name="billing.abc_def",
                short_name="abc_def",
                file_path="repo/abc_def.py",
                line_start=1,
                line_end=20,
                signature="class abc_def",
                docstring="match exact underscore",
            )
        )
        session.add(
            CodeModule(
                id=stale_id,
                project_id=pid,
                module_type="class",
                qualified_name="billing.StaleHelper",
                short_name="StaleHelper",
                file_path="repo/stale.py",
                line_start=1,
                line_end=5,
                is_stale=True,
            )
        )
        session.add(
            CodeModule(
                id=wildcard_id,
                project_id=pid,
                module_type="class",
                qualified_name="billing.abcXdef",
                short_name="abcXdef",
                file_path="repo/abcXdef.py",
                line_start=1,
                line_end=10,
                signature="class abcXdef",
                docstring="wildcard decoy",
            )
        )
        session.add(
            CodeModule(
                id=other_id,
                project_id=other_pid,
                module_type="class",
                qualified_name="billing.abc_def",
                short_name="abc_def",
                file_path="other/abc_def.py",
                line_start=1,
                line_end=20,
                signature="class abc_def",
                docstring="other project",
            )
        )
        await session.flush()
        session.add(
            CodeDependency(
                project_id=pid,
                source_module_id=target_id,
                target_module_id=stale_id,
                dep_type="call",
                confidence=0.8,
                evidence={},
            )
        )
        await session.commit()

    result = search_code_modules(sync_factory, project_id, "abc_def", limit=10)
    names = [item["short_name"] for item in result["items"]]
    assert "abc_def" in names
    assert "abcXdef" not in names
    assert len(names) == 1
    assert other_id not in {uuid.UUID(item["code_module_id"]) for item in result["items"]}
    first = result["items"][0]
    assert all(
        dep["qualified_name"] != "billing.StaleHelper"
        for dep in first.get("dependencies", [])
    )


async def test_search_code_modules_orders_by_relevance_and_reports_truncation(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="code-search-trunc")
    pid = uuid.UUID(project_id)
    async with factory() as session:
        for name, docstring in (
            ("LimitPriceService", "医保限价"),
            ("OtherService", "调用 LimitPriceService"),
            ("Helper", "辅助"),
        ):
            session.add(
                CodeModule(
                    project_id=pid,
                    module_type="class",
                    qualified_name=f"billing.{name}",
                    short_name=name,
                    file_path=f"repo/{name}.py",
                    line_start=1,
                    line_end=10,
                    signature=f"class {name}",
                    docstring=docstring,
                )
            )
        await session.commit()

    result = search_code_modules(
        sync_factory, project_id, "LimitPriceService", limit=1, max_candidates=1
    )
    assert result["truncated"] is True
    assert result["candidate_count"] == 1
    assert result["items"][0]["short_name"] == "LimitPriceService"


async def test_read_code_impact_separates_legacy_links_and_ignores_generic_tokens(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="impact-legacy")
    pid = uuid.UUID(project_id)
    chunk_id = uuid.uuid4()
    keep_module_id = uuid.uuid4()
    generic_module_id = uuid.uuid4()
    async with factory() as session:
        session.add_all(
            [
                CodeModule(
                    id=keep_module_id,
                    project_id=pid,
                    module_type="class",
                    qualified_name="billing.KeepService",
                    short_name="KeepService",
                    file_path="billing/keep.py",
                    line_start=1,
                ),
                CodeModule(
                    id=generic_module_id,
                    project_id=pid,
                    module_type="class",
                    qualified_name="billing.ListService",
                    short_name="ListService",
                    file_path="billing/list.py",
                    line_start=1,
                ),
            ]
        )
        session.add(
            Chunk(
                id=chunk_id,
                project_id=pid,
                chunk_type="paragraph",
                content="需求 v2.20-限价助手:v1 片段含 16 编号",
                position=0,
            )
        )
        await session.flush()
        session.add_all(
            [
                RequirementCodeLink(
                    project_id=pid,
                    chunk_id=chunk_id,
                    code_module_id=keep_module_id,
                    link_type="filename_match",
                    confidence=0.65,
                    evidence="需求片段命中代码标识符: limitprice",
                    evidence_json={},
                ),
                RequirementCodeLink(
                    project_id=pid,
                    chunk_id=chunk_id,
                    code_module_id=generic_module_id,
                    link_type="filename_match",
                    confidence=0.65,
                    evidence="需求片段命中代码标识符: list",
                    evidence_json={},
                ),
            ]
        )
        await session.commit()

    result = read_code_impact(
        sync_factory,
        project_id,
        file_paths=[],
        requirement_identifiers=["v2.20-限价助手:v1"],
        depth=1,
        limit=50,
    )
    assert result["direct"] == []
    assert len(result["legacy"]) == 1
    legacy = result["legacy"][0]
    assert legacy["code_module_id"] == str(keep_module_id)
    assert legacy["classification"] == "candidate"
    assert legacy["legacy"] is True
    assert legacy["source"] == "requirement_code_links_legacy"
    assert all(item["code_module_id"] != str(generic_module_id) for item in result["legacy"])

    # 短数字 release/external id（16）不参与 legacy chunk 词面匹配，避免全量噪声
    numeric = read_code_impact(
        sync_factory,
        project_id,
        file_paths=[],
        requirement_identifiers=["16"],
        depth=1,
        limit=50,
    )
    assert numeric["legacy"] == []


async def test_read_requirement_code_context_prefers_new_model_links(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="context-links")
    pid = uuid.UUID(project_id)
    req_id = uuid.uuid4()
    module_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            CodeModule(
                id=module_id,
                project_id=pid,
                module_type="class",
                qualified_name="billing.LimitService",
                short_name="LimitService",
                file_path="billing/limit.py",
                line_start=1,
                line_end=20,
            )
        )
        session.add(
            RequirementCodeLink(
                project_id=pid,
                requirement_node_id=req_id,
                requirement_key="REQ-CTX:v1",
                code_module_id=module_id,
                link_type="annotation",
                confidence=0.7,
                evidence="需求文本标识符命中",
                evidence_json={"signal": "identifier_match"},
            )
        )
        await session.commit()
    context = read_requirement_code_context(
        sync_factory,
        project_id,
        [str(req_id), "REQ-CTX:v1"],
        limit=5,
        include_legacy=True,
    )
    assert context["total"] == 1
    item = context["items"][0]
    assert item["node_type"] == "CodeModule"
    assert item["link_type"] == "annotation"
    assert item["classification"] == "candidate"
    assert item["source_kind"] == "rule_candidate_legacy"
    assert item["evidence_detail"]["signal"] == "identifier_match"
    assert item["legacy"] is False

    linked = read_requirement_links_for_modules(
        sync_factory, project_id, [str(module_id)], limit=10
    )
    assert linked["total"] == 1
    assert linked["truncated"] is False
    assert linked["items"][0]["requirement_key"] == "REQ-CTX:v1"
    assert linked["items"][0]["classification"] == "candidate"


async def test_read_code_impact_filters_generic_annotation_tokens(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="generic-annotation")
    pid = uuid.UUID(project_id)
    req_id = uuid.uuid4()
    generic_module = uuid.uuid4()
    specific_module = uuid.uuid4()
    async with factory() as session:
        session.add_all(
            [
                CodeModule(
                    id=generic_module,
                    project_id=pid,
                    module_type="class",
                    qualified_name="billing.Category",
                    short_name="category",
                    file_path="billing/category.py",
                    line_start=1,
                ),
                CodeModule(
                    id=specific_module,
                    project_id=pid,
                    module_type="class",
                    qualified_name="billing.LimitPriceService",
                    short_name="LimitPriceService",
                    file_path="billing/limit_service.py",
                    line_start=1,
                ),
            ]
        )
        session.add_all(
            [
                RequirementCodeLink(
                    project_id=pid,
                    requirement_node_id=req_id,
                    requirement_key="REQ-GENERIC:v1",
                    code_module_id=generic_module,
                    link_type="annotation",
                    confidence=0.7,
                    evidence="需求文本标识符 category 命中代码模块 category",
                    evidence_json={"signal": "identifier_match", "token": "category"},
                ),
                RequirementCodeLink(
                    project_id=pid,
                    requirement_node_id=req_id,
                    requirement_key="REQ-GENERIC:v1",
                    code_module_id=specific_module,
                    link_type="annotation",
                    confidence=0.7,
                    evidence="需求文本标识符 limitprice 命中代码模块 LimitPriceService",
                    evidence_json={"signal": "identifier_match", "token": "limitprice"},
                ),
            ]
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
    names = [item["short_name"] for item in result["direct"]]
    assert "LimitPriceService" in names
    assert "category" not in names
    context = read_requirement_code_context(
        sync_factory, project_id, [str(req_id)], limit=5
    )
    assert [item["short_name"] for item in context["items"]] == ["LimitPriceService"]


async def test_read_code_impact_matches_directory_prefix_and_release_code(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="prefix-release-code")
    pid = uuid.UUID(project_id)
    req_id = uuid.uuid4()
    module_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            CodeModule(
                id=module_id,
                project_id=pid,
                module_type="class",
                qualified_name="billing.services.LimitService",
                short_name="LimitService",
                file_path="repo/billing/services/limit.py",
                line_start=1,
                line_end=20,
            )
        )
        session.add(
            RequirementCodeLink(
                project_id=pid,
                requirement_node_id=req_id,
                requirement_key="REL-1:v2",
                code_module_id=module_id,
                link_type="rule_match",
                confidence=0.9,
                evidence="ModuleProfile related_requirements 命中 REL-1",
                evidence_json={"signal": "module_profile_related_requirements"},
            )
        )
        await session.commit()
    result = read_code_impact(
        sync_factory,
        project_id,
        file_paths=["billing/services"],
        requirement_identifiers=["REL-1"],
        depth=0,
        limit=10,
    )
    assert len(result["direct"]) == 1
    assert result["direct"][0]["code_module_id"] == str(module_id)
    assert result["direct"][0]["classification"] == "confirmed"


async def test_generic_annotation_links_do_not_starve_valid_links(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="generic-pagination")
    pid = uuid.UUID(project_id)
    req_id = uuid.uuid4()
    module_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            CodeModule(
                id=module_id,
                project_id=pid,
                module_type="class",
                qualified_name="billing.LimitService",
                short_name="LimitService",
                file_path="billing/limit.py",
                line_start=1,
                line_end=20,
            )
        )
        generic_links = [
            RequirementCodeLink(
                project_id=pid,
                requirement_node_id=req_id,
                requirement_key="REQ-VALID:v1",
                code_module_id=module_id,
                link_type="annotation",
                confidence=0.9,
                evidence=f"需求文本标识符 category 命中代码模块 category {idx}",
                evidence_json={},
            )
            for idx in range(205)
        ]
        session.add_all(generic_links)
        session.add(
            RequirementCodeLink(
                project_id=pid,
                requirement_node_id=req_id,
                requirement_key="REQ-VALID:v1",
                code_module_id=module_id,
                link_type="annotation",
                confidence=0.5,
                evidence="需求文本标识符 limitprice 命中代码模块 LimitService",
                evidence_json={"signal": "identifier_match", "token": "limitprice"},
            )
        )
        await session.commit()
    context = read_requirement_code_context(
        sync_factory, project_id, [str(req_id), "REQ-VALID:v1"], limit=5
    )
    assert [item["short_name"] for item in context["items"]] == ["LimitService"]
    linked = read_requirement_links_for_modules(
        sync_factory, project_id, [str(module_id)], limit=1
    )
    assert linked["items"][0]["requirement_key"] == "REQ-VALID:v1"
    assert linked["items"][0]["code_module_id"] == str(module_id)


async def test_read_code_impact_reports_legacy_total_and_module_requirement_truncation(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    sync_factory = runtime_pg["sync_factory"]
    project_id = await seed_project(factory, name="legacy-total")
    pid = uuid.UUID(project_id)
    chunk_id = uuid.uuid4()
    module_ids = [uuid.uuid4() for _ in range(3)]
    req_ids = [uuid.uuid4() for _ in range(2)]
    async with factory() as session:
        session.add_all(
            [
                CodeModule(
                    id=mid,
                    project_id=pid,
                    module_type="class",
                    qualified_name=f"billing.LegacyService{idx}",
                    short_name=f"LegacyService{idx}",
                    file_path=f"billing/legacy_{idx}.py",
                    line_start=1,
                )
                for idx, mid in enumerate(module_ids)
            ]
        )
        session.add(
            Chunk(
                id=chunk_id,
                project_id=pid,
                chunk_type="paragraph",
                content="需求 LEGACY-KEY:v1 片段",
                position=0,
            )
        )
        await session.flush()
        for idx, mid in enumerate(module_ids):
            session.add(
                RequirementCodeLink(
                    project_id=pid,
                    chunk_id=chunk_id,
                    code_module_id=mid,
                    link_type="filename_match",
                    confidence=0.65,
                    evidence=f"需求片段命中代码标识符: legacy{idx}",
                    evidence_json={},
                )
            )
        session.add_all(
            [
                RequirementCodeLink(
                    project_id=pid,
                    requirement_node_id=req_ids[0],
                    requirement_key="REQ-A:v1",
                    code_module_id=module_ids[0],
                    link_type="annotation",
                    confidence=0.7,
                    evidence="a",
                    evidence_json={},
                ),
                RequirementCodeLink(
                    project_id=pid,
                    requirement_node_id=req_ids[1],
                    requirement_key="REQ-B:v1",
                    code_module_id=module_ids[0],
                    link_type="annotation",
                    confidence=0.7,
                    evidence="b",
                    evidence_json={},
                ),
            ]
        )
        await session.commit()

    result = read_code_impact(
        sync_factory,
        project_id,
        file_paths=[],
        requirement_identifiers=["LEGACY-KEY:v1"],
        depth=1,
        limit=50,
        legacy_limit=1,
    )
    assert len(result["legacy"]) == 1
    assert result["legacy_total"] == 3
    assert result["truncated"] is True

    # 多模块指向同一需求时不应误报 truncated；存在第二个 distinct 需求才截断
    single = read_requirement_links_for_modules(
        sync_factory, project_id, [str(module_ids[0])], limit=1
    )
    assert single["total"] == 1
    assert single["truncated"] is True
    # 仅一个 distinct 需求、多行重复链接 -> 不误报
    async with factory() as session:
        session.add(
            RequirementCodeLink(
                project_id=pid,
                requirement_node_id=req_ids[0],
                requirement_key="REQ-A:v1",
                code_module_id=module_ids[1],
                link_type="rule_match",
                confidence=0.8,
                evidence="dup req",
                evidence_json={},
            )
        )
        await session.commit()
    dedup = read_requirement_links_for_modules(
        sync_factory, project_id, [str(module_ids[0]), str(module_ids[1])], limit=2
    )
    assert dedup["total"] == 2
    assert dedup["truncated"] is False
