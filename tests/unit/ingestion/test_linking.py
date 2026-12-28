"""需求—代码关联生成器测试。"""

from __future__ import annotations

import uuid

from reqradar.ingestion.linking import build_requirement_links


def test_build_requirement_links_uses_module_profile_and_identifiers():
    req_profile = {
        "node_id": str(uuid.uuid4()),
        "requirement_key": "SYS-100",
        "title": "医保结算收费优化",
        "content": "收费单需要保存 insurance_settlement_id 并展示结算明细",
        "properties": {"external_id": "SYS-100"},
    }
    req_text = {
        "node_id": str(uuid.uuid4()),
        "requirement_key": "SYS-200",
        "title": "挂号费名字拼接",
        "content": "RegistrationFeeHelper 负责拼接挂号费名称",
        "properties": {},
    }
    modules = [
        {
            "id": str(uuid.uuid4()),
            "file_path": "outpatient-service/application/app_charge/views.py",
            "qualified_name": "views.ChargeViewSet",
            "short_name": "ChargeViewSet",
            "module_type": "class",
            "line_start": 10,
        },
        {
            "id": str(uuid.uuid4()),
            "file_path": "outpatient-service/application/app_register/helpers.py",
            "qualified_name": "helpers.RegistrationFeeHelper",
            "short_name": "RegistrationFeeHelper",
            "module_type": "class",
            "line_start": 20,
        },
    ]
    profiles = [
        {
            "node_id": str(uuid.uuid4()),
            "title": "门诊服务",
            "properties": {
                "module_name": "门诊服务",
                "paths": ["outpatient-service"],
                "related_requirements": ["SYS-100"],
            },
        }
    ]
    links = build_requirement_links([req_profile, req_text], modules, profiles)
    by_req: dict[str, list[dict]] = {}
    for link in links:
        by_req.setdefault(link["requirement_key"] or "", []).append(link)

    assert any(
        link["link_type"] == "rule_match" and link["confidence"] == 0.9
        for link in by_req["SYS-100"]
    )
    assert any(link["link_type"] == "annotation" for link in by_req["SYS-200"])
    for link in links:
        assert link["requirement_node_id"]
        assert link["code_module_id"]
        assert link["evidence"]
        assert link["rule_version"] == "links-v1"


def test_build_requirement_links_reads_module_source_code_refs():
    req = {
        "node_id": str(uuid.uuid4()),
        "requirement_key": "SYS-300",
        "title": "模块引用路径",
        "content": "更新收费视图",
        "properties": {"external_id": "SYS-300"},
    }
    module = {
        "id": str(uuid.uuid4()),
        "file_path": "outpatient-service/application/app_charge/views.py",
        "qualified_name": "views.ChargeViewSet",
        "short_name": "ChargeViewSet",
        "module_type": "class",
        "line_start": 1,
    }
    profile = {
        "node_id": str(uuid.uuid4()),
        "title": "收费模块",
        "properties": {
            "module_name": "收费模块",
            "related_requirements": ["SYS-300"],
        },
        "source": {
            "origin": "user",
            "code_refs": [
                {
                    "source_id": "repo:p",
                    "file_path": "application/app_charge",
                    "symbol_kind": "directory",
                }
            ],
        },
    }
    links = build_requirement_links([req], [module], [profile])
    assert any(
        link["link_type"] == "rule_match"
        and link["code_module_id"] == module["id"]
        and link["evidence_json"].get("paths_source") == "code_refs"
        for link in links
    )
