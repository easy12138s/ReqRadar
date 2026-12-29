"""注册表/本体/Schema/FTS 一致性单元测试。"""

from __future__ import annotations

import pytest

from reqradar.knowledge_svc.knowledge import schema
from reqradar.knowledge_svc.knowledge.fts import (
    build_create_trigger_sql,
    build_trigger_function_sql,
)
from reqradar.knowledge_svc.knowledge.registry import (
    EDGE_TYPE_DEFS,
    EDGE_TYPES,
    NODE_TYPE_DEFS,
    NODE_TYPES,
    canonical_node_type,
    legacy_node_type,
)


def test_registry_field_consistency():
    for name, defn in NODE_TYPE_DEFS.items():
        assert defn.name == name
        assert defn.required_fields <= defn.required_fields | defn.optional_fields
        allowed = defn.required_fields | defn.optional_fields
        assert set(defn.embed_fields) <= allowed, name
        assert set(defn.fts_fields) <= allowed, name
        assert set(defn.identity_fields) <= allowed, name
        assert set(defn.rerank_extra_fields) <= allowed, name
        for field_name, values in defn.enums.items():
            assert field_name in allowed, (name, field_name)
            assert values, (name, field_name)


def test_edge_endpoint_constraints_declared_and_valid():
    for name, defn in EDGE_TYPE_DEFS.items():
        assert defn.name == name
        assert defn.allowed_sources is not None, name
        assert defn.allowed_targets is not None, name
        assert defn.allowed_sources <= NODE_TYPES, name
        assert defn.allowed_targets <= NODE_TYPES, name
    assert frozenset(EDGE_TYPE_DEFS) == EDGE_TYPES


def test_new_reqradar_node_types_registered():
    for name in ("ModuleProfile", "Constraint", "Glossary", "Risk", "Incident"):
        assert name in NODE_TYPES
    assert canonical_node_type("module_profile") == "ModuleProfile"
    assert canonical_node_type("architecture_constraint") == "Constraint"
    assert canonical_node_type("historical_decision") == "Decision"


def test_legacy_aliases_have_single_source_in_registry():
    expected = {
        "glossary": "Glossary",
        "module_profile": "ModuleProfile",
        "constraint": "Constraint",
        "architecture_constraint": "Constraint",
        "decision": "Decision",
        "historical_decision": "Decision",
        "risk": "Risk",
        "requirement": "Requirement",
        "incident": "Incident",
        "project_profile": "ProjectProfile",
        "pattern": "ProjectProfile",
        "code_snippet": "CodeSnippet",
        "solution": "Solution",
        "design_intent": "DesignIntent",
        "pitfall": "Pitfall",
    }
    for legacy, canonical in expected.items():
        assert canonical_node_type(legacy) == canonical
    for canonical, legacy in (
        ("Glossary", "glossary"),
        ("ModuleProfile", "module_profile"),
        ("Constraint", "constraint"),
        ("Decision", "decision"),
        ("Risk", "risk"),
        ("Requirement", "requirement"),
        ("Incident", "incident"),
        ("ProjectProfile", "project_profile"),
        ("CodeSnippet", "code_snippet"),
        ("Solution", "solution"),
        ("DesignIntent", "design_intent"),
        ("Pitfall", "pitfall"),
    ):
        assert legacy_node_type(canonical) == legacy

    from services.integration.client import canonical_knowledge_types

    assert canonical_knowledge_types(["architecture_constraint", "historical_decision"]) == [
        "Constraint",
        "Decision",
    ]


def test_fts_trigger_sql_covers_registry_types():
    sql = build_trigger_function_sql()
    for name, defn in NODE_TYPE_DEFS.items():
        if defn.fts_fields:
            assert f"WHEN '{name}'" in sql, name
            for field_name in defn.fts_fields:
                assert f"NEW.properties->>'{field_name}'" in sql, (name, field_name)
    assert "trg_knowledge_node_tsv" in build_create_trigger_sql()
    assert "knowledge.knowledge_node" in build_create_trigger_sql()


def test_validate_node_new_types_and_errors():
    schema.validate_node(
        "Glossary",
        {"term": "令牌", "definition": "认证凭证", "aliases": ["token"]},
    )
    schema.validate_node(
        "Risk",
        {"risk_description": "数据丢失", "severity": "high", "likelihood": "medium"},
    )
    with pytest.raises(schema.SchemaValidationError):
        schema.validate_node("Risk", {"risk_description": "x", "severity": "P0"})
    with pytest.raises(schema.SchemaValidationError):
        schema.validate_node("Glossary", {"term": "x"})
    with pytest.raises(schema.SchemaValidationError):
        schema.validate_node("Glossary", {"term": "x", "definition": "y", "unknown": 1})
    with pytest.raises(schema.SchemaValidationError):
        schema.validate_node("NotAType", {})


def test_module_profile_business_contract_fields():
    schema.validate_node(
        "ModuleProfile",
        {
            "module_name": "auth",
            "responsibility": "认证与授权",
            "module_kind": "business",
            "business_domain": "身份安全",
            "boundary": "负责登录/令牌签发，不负责用户资料维护",
            "inputs": ["登录凭证", "刷新令牌"],
            "outputs": ["访问令牌", "审计事件"],
            "related_requirements": ["REQ-001", "REQ-002"],
        },
    )
    schema.validate_node(
        "ModuleProfile",
        {"module_name": "api", "responsibility": "接口层", "module_kind": "code_directory"},
    )
    with pytest.raises(schema.SchemaValidationError):
        schema.validate_node(
            "ModuleProfile",
            {"module_name": "api", "responsibility": "接口层", "module_kind": "invalid"},
        )


def test_validate_edge_endpoints():
    schema.validate_edge_endpoints("implements", "Requirement", "CodeSnippet")
    schema.validate_edge_endpoints("mitigates", "Solution", "Risk")
    schema.validate_edge_endpoints("violates", "CodeSnippet", "Constraint")
    with pytest.raises(schema.SchemaValidationError):
        schema.validate_edge_endpoints("implements", "CodeSnippet", "Requirement")
    with pytest.raises(schema.SchemaValidationError):
        schema.validate_edge_endpoints("mitigates", "Solution", "Constraint")
    with pytest.raises(schema.SchemaValidationError):
        schema.validate_edge_endpoints("violates", "Constraint", "CodeSnippet")
    with pytest.raises(schema.SchemaValidationError):
        schema.validate_edge_endpoints("not_an_edge", "Requirement", "CodeSnippet")


def test_validate_attribution_requires_project():
    schema.validate_attribution("Requirement", project_id="p")
    with pytest.raises(schema.SchemaValidationError):
        schema.validate_attribution("Requirement", project_id=None)
    with pytest.raises(schema.SchemaValidationError):
        schema.validate_attribution("Glossary", project_id="")
