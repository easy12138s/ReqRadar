"""Runtime Wiki Agent 工具单测。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from reqradar.cognitive_rt.cognition.tools.runtime_wiki import (
    PromoteWikiEntryTool,
    ReadRuntimeWikiTool,
    WriteRuntimeWikiTool,
)
from reqradar.cognitive_rt.runtime.wiki import RuntimeWikiService
from reqradar.kernel.models import CognitiveSession


async def _seed_session(async_factory, project_id: str) -> str:
    session_id = str(uuid4())
    async with async_factory() as session:
        session.add(
            CognitiveSession(
                session_id=UUID(session_id),
                project_id=UUID(project_id),
                status="ready",
                config={},
                state={},
                status_history=[],
            )
        )
        await session.commit()
    return session_id


@pytest.fixture
async def tool_env(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    session_id = await _seed_session(factory, project_id)
    wiki_service = RuntimeWikiService(factory)
    return {
        "factory": factory,
        "project_id": project_id,
        "session_id": session_id,
        "wiki_service": wiki_service,
    }


class FakeKnowledgeClient:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def submit(self, principal, **kwargs):
        self.calls.append({"principal": principal, **kwargs})
        return {
            "batch_id": "batch-1",
            "decision": "pending",
            "operation_id": kwargs["operation_id"],
        }


class TestRuntimeWikiTools:
    async def test_write_and_read_tool(self, tool_env):
        write_tool = WriteRuntimeWikiTool(
            session_id=tool_env["session_id"],
            project_id=tool_env["project_id"],
            wiki_service=tool_env["wiki_service"],
        )
        result = await write_tool.execute(
            section="findings",
            key="auth",
            content="登录缺少限流",
            tags=["auth"],
            confidence=0.8,
        )
        assert result.success is True, result.error
        assert result.structured_data["wiki"]["revision"] == 1
        assert result.structured_data["entry_id"] == result.structured_data["wiki"]["entries"][0]["id"]
        assert result.structured_data["entry_id"] in result.data

        read_tool = ReadRuntimeWikiTool(
            session_id=tool_env["session_id"],
            project_id=tool_env["project_id"],
            wiki_service=tool_env["wiki_service"],
        )
        read_result = await read_tool.execute()
        assert read_result.success is True
        wiki = read_result.structured_data["wiki"]
        assert wiki["entries"][0]["key"] == "auth"

    async def test_write_tool_rejects_missing_params_and_frozen(self, tool_env):
        write_tool = WriteRuntimeWikiTool(
            session_id=tool_env["session_id"],
            project_id=tool_env["project_id"],
            wiki_service=tool_env["wiki_service"],
        )
        missing = await write_tool.execute(section="", key="k", content="v")
        assert missing.success is False

        await tool_env["wiki_service"].ensure_wiki(tool_env["session_id"], tool_env["project_id"])
        await tool_env["wiki_service"].freeze_wiki(tool_env["session_id"])
        frozen = await write_tool.execute(section="s", key="k", content="v")
        assert frozen.success is False
        assert "WIKI_FROZEN" in frozen.error

    async def test_write_tool_rejects_cross_project(self, tool_env, seed_project):
        other_project = await seed_project(tool_env["factory"], name="other")
        write_tool = WriteRuntimeWikiTool(
            session_id=tool_env["session_id"],
            project_id=other_project,
            wiki_service=tool_env["wiki_service"],
        )
        result = await write_tool.execute(section="s", key="k", content="v")
        assert result.success is False
        assert "WIKI_ACCESS_DENIED" in result.error

    async def test_promote_tool_submits_idempotent_candidate(self, tool_env):
        wiki = await tool_env["wiki_service"].upsert_entry(
            tool_env["session_id"],
            tool_env["project_id"],
            section="findings",
            key="term:token",
            content="Token 是接口鉴权令牌",
            tags=["glossary"],
            source_refs=[{"evidence_id": "ev-1"}],
        )
        entry_id = wiki["entries"][0]["id"]
        client = FakeKnowledgeClient()
        tool = PromoteWikiEntryTool(
            session_id=tool_env["session_id"],
            project_id=tool_env["project_id"],
            wiki_service=tool_env["wiki_service"],
            knowledge_client=client,
        )
        result = await tool.execute(
            entry_id=entry_id,
            entity_type="Glossary",
            title="Token",
            properties={"term": "Token", "definition": "接口鉴权令牌"},
        )
        assert result.success is True, result.error
        assert len(client.calls) == 1
        call = client.calls[0]
        assert call["operation_id"] == (
            f"{tool_env['session_id']}:wiki:{entry_id}:{wiki['revision']}"
        )
        assert call["project_id"] == tool_env["project_id"]
        payload = call["items"][0]["payload"]
        assert call["items"][0]["entity_type"] == "Glossary"
        assert payload["source"]["wiki_revision"] == wiki["revision"]
        assert payload["source"]["session_id"] == tool_env["session_id"]
        assert payload["source"]["wiki_entry_id"] == entry_id
        assert payload["source"]["evidence_id"] == "ev-1"
        assert call["principal"].caller_service == "cognitive-rt"

        # 重复调用同一 entry/revision 使用相同 operation_id（幂等）
        again = await tool.execute(
            entry_id=entry_id,
            entity_type="Glossary",
            title="Token",
            properties={"term": "Token", "definition": "接口鉴权令牌"},
        )
        assert again.success is True
        assert client.calls[1]["operation_id"] == call["operation_id"]

    async def test_promote_tool_resolves_section_key_and_unique_key_alias(self, tool_env):
        wiki = await tool_env["wiki_service"].upsert_entry(
            tool_env["session_id"],
            tool_env["project_id"],
            section="findings",
            key="glossary_return_invoice",
            content="退换货与发票关键规则",
            tags=["glossary"],
        )
        entry_id = wiki["entries"][0]["id"]
        client = FakeKnowledgeClient()
        tool = PromoteWikiEntryTool(
            session_id=tool_env["session_id"],
            project_id=tool_env["project_id"],
            wiki_service=tool_env["wiki_service"],
            knowledge_client=client,
        )

        by_key = await tool.execute(
            entry_id="glossary_return_invoice",
            entity_type="Glossary",
            title="退换货与发票规则",
        )
        assert by_key.success is True, by_key.error
        assert client.calls[-1]["items"][0]["payload"]["source"]["wiki_entry_id"] == entry_id
        assert client.calls[-1]["items"][0]["entity_type"] == "Glossary"

        by_section_key = await tool.execute(
            entry_id="findings/glossary_return_invoice",
            entity_type="Glossary",
            title="退换货与发票规则",
        )
        assert by_section_key.success is True, by_section_key.error
        assert client.calls[-1]["operation_id"] == client.calls[-2]["operation_id"]

        missing = await tool.execute(entry_id="wiki-id-not-entry", entity_type="Glossary", title="x")
        assert missing.success is False
        assert "WIKI_NOT_FOUND" in missing.error
        assert entry_id in missing.error

    async def test_promote_tool_rejects_other_session_entry(self, tool_env):
        wiki = await tool_env["wiki_service"].upsert_entry(
            tool_env["session_id"],
            tool_env["project_id"],
            section="s",
            key="k",
            content="v",
        )
        entry_id = wiki["entries"][0]["id"]
        other_session = await _seed_session(tool_env["factory"], tool_env["project_id"])
        client = FakeKnowledgeClient()
        tool = PromoteWikiEntryTool(
            session_id=other_session,
            project_id=tool_env["project_id"],
            wiki_service=tool_env["wiki_service"],
            knowledge_client=client,
        )
        result = await tool.execute(entry_id=entry_id, entity_type="Glossary", title="x")
        assert result.success is False
        assert "WIKI_NOT_FOUND" in result.error
        assert client.calls == []

    async def test_runner_factory_registers_wiki_tools(self, tool_env, scripted_llm_client):
        from reqradar.cognitive_rt.runtime.runner_factory import create_runner_components

        _, _, registry = create_runner_components(
            session_id=tool_env["session_id"],
            requirement_text="需求",
            project_id=tool_env["project_id"],
            user_id="user-1",
            config={"depth": "quick"},
            llm_client=scripted_llm_client,
            wiki_service=tool_env["wiki_service"],
        )
        names = set(registry.list_names())
        assert {"read_runtime_wiki", "write_runtime_wiki", "promote_wiki_entry"} <= names
        result = await registry.execute_with_permissions(
            "write_runtime_wiki", section="s", key="k", content="v"
        )
        assert result.success is True, result.error
