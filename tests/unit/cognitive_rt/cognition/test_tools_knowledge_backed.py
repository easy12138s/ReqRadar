"""Agent 内置工具接入 knowledge-service / 仓库检索的回归测试。"""

from __future__ import annotations

import pytest

from reqradar.cognitive_rt.cognition.tools.get_contributors import GetContributorsTool
from reqradar.cognitive_rt.cognition.tools.get_dependencies import GetDependenciesTool
from reqradar.cognitive_rt.cognition.tools.get_project_profile import GetProjectProfileTool
from reqradar.cognitive_rt.cognition.tools.get_terminology import GetTerminologyTool
from reqradar.cognitive_rt.cognition.tools.list_modules import ListModulesTool
from reqradar.cognitive_rt.cognition.tools.read_module_summary import ReadModuleSummaryTool
from reqradar.cognitive_rt.cognition.tools.search_code import SearchCodeTool
from reqradar.cognitive_rt.cognition.tools.search_git_history import SearchGitHistoryTool
from reqradar.cognitive_rt.cognition.tools.search_requirements import SearchRequirementsTool

PROJECT_ID = "11111111-1111-1111-1111-111111111111"


class FakeKnowledgeClient:
    def __init__(self):
        self.list_calls: list[dict] = []
        self.search_calls: list[dict] = []

    async def list_nodes(self, principal, *, params=None):
        self.list_calls.append({"principal": principal, "params": params})
        node_type = (params or {}).get("node_type")
        if node_type == "ProjectProfile":
            return {
                "items": [
                    {
                        "node_id": "n-profile",
                        "type": "ProjectProfile",
                        "title": "Demo Auth",
                        "content": "邮箱登录示例项目",
                        "properties": {
                            "name": "Demo Auth",
                            "description": "邮箱登录示例项目",
                            "tech_stack": {"languages": ["Python"]},
                            "architecture": "单体",
                        },
                    }
                ]
            }
        if node_type == "Glossary":
            return {
                "items": [
                    {
                        "node_id": "n-term",
                        "type": "Glossary",
                        "title": "邮箱登录",
                        "content": "邮箱登录定义",
                        "properties": {
                            "term": "邮箱登录",
                            "definition": "使用邮箱和密码认证",
                            "domain": "auth",
                        },
                    }
                ]
            }
        if node_type == "ModuleProfile":
            return {
                "items": [
                    {
                        "node_id": "n-mod",
                        "type": "ModuleProfile",
                        "title": "auth",
                        "content": "认证模块",
                        "properties": {
                            "module_name": "auth",
                            "responsibility": "负责登录认证",
                            "module_kind": "business",
                            "paths": ["auth.py"],
                            "depends_on_modules": ["session_store"],
                        },
                    },
                    {
                        "node_id": "n-dir",
                        "type": "ModuleProfile",
                        "title": "legacy_dir",
                        "content": "目录扫描描述",
                        "properties": {
                            "module_name": "legacy_dir",
                            "responsibility": "目录扫描描述",
                            "module_kind": "code_directory",
                            "paths": ["legacy_dir"],
                        },
                    },
                ]
            }
        return {"items": []}

    async def search(self, principal, project_id, query, **kwargs):
        self.search_calls.append(
            {"principal": principal, "project_id": project_id, "query": query, **kwargs}
        )
        return {
            "fused": [
                {
                    "node_id": "n-req",
                    "node_type": "Requirement",
                    "title": "邮箱登录需求",
                    "content": "支持邮箱密码登录与失败锁定",
                    "rank_score": 0.8,
                }
            ]
        }


@pytest.mark.asyncio
async def test_search_code_uses_repo_path_when_no_code_graph(tmp_path):
    (tmp_path / "auth.py").write_text(
        "def login(email, password):\n    return email and password\n", encoding="utf-8"
    )
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "skip.py").write_text("def login(): pass\n", encoding="utf-8")

    tool = SearchCodeTool(repo_path=str(tmp_path))
    result = await tool.execute(keyword="login", symbol_type="function")
    assert result.success is True
    assert "auth.py:1" in result.data
    assert "node_modules" not in result.data


@pytest.mark.asyncio
async def test_knowledge_backed_tools_use_knowledge_service():
    client = FakeKnowledgeClient()

    profile = await GetProjectProfileTool(
        knowledge_client=client, project_id=PROJECT_ID, session_id="s-1"
    ).execute()
    assert profile.success and "Demo Auth" in profile.data and "Python" in profile.data

    terms = await GetTerminologyTool(
        knowledge_client=client, project_id=PROJECT_ID, session_id="s-1"
    ).execute()
    assert terms.success and "邮箱登录" in terms.data

    modules = await ListModulesTool(
        knowledge_client=client, project_id=PROJECT_ID, session_id="s-1"
    ).execute()
    assert modules.success and "auth" in modules.data and "负责登录认证" in modules.data
    assert "legacy_dir" not in modules.data

    modules_with_dirs = await ListModulesTool(
        knowledge_client=client, project_id=PROJECT_ID, session_id="s-1"
    ).execute(include_code_directories=True)
    assert modules_with_dirs.success and "legacy_dir" in modules_with_dirs.data

    summary = await ReadModuleSummaryTool(
        knowledge_client=client, project_id=PROJECT_ID, session_id="s-1"
    ).execute(module_name="auth")
    assert summary.success and "路径: auth.py" in summary.data
    code_dir_summary = await ReadModuleSummaryTool(
        knowledge_client=client, project_id=PROJECT_ID, session_id="s-1"
    ).execute(module_name="legacy_dir")
    assert code_dir_summary.success and "未找到模块" in code_dir_summary.data

    deps = await GetDependenciesTool(
        knowledge_client=client, project_id=PROJECT_ID, session_id="s-1"
    ).execute(module="auth")
    assert deps.success and "session_store" in deps.data
    code_dir_deps = await GetDependenciesTool(
        knowledge_client=client, project_id=PROJECT_ID, session_id="s-1"
    ).execute(module="legacy_dir")
    assert code_dir_deps.success and "未找到匹配的 ModuleProfile" in code_dir_deps.data

    reqs = await SearchRequirementsTool(
        knowledge_client=client, project_id=PROJECT_ID, session_id="s-1"
    ).execute(query="邮箱登录", top_k=3)
    assert reqs.success and "邮箱登录需求" in reqs.data
    assert client.search_calls[-1]["node_types"] == [
        "Requirement",
        "Solution",
        "DesignIntent",
        "Constraint",
    ]

    history = await SearchGitHistoryTool(
        knowledge_client=client, project_id=PROJECT_ID, session_id="s-1"
    ).execute(query="登录事故", top_k=3)
    assert history.success
    assert client.search_calls[-1]["node_types"] == ["Incident", "Pitfall", "Decision"]


@pytest.mark.asyncio
async def test_contributors_tool_handles_non_git_repo(tmp_path):
    (tmp_path / "auth.py").write_text("def login(): pass\n", encoding="utf-8")
    tool = GetContributorsTool(repo_path=str(tmp_path))
    result = await tool.execute(file_path="auth.py")
    assert result.success is True
    assert "未找到" in result.data


@pytest.mark.asyncio
async def test_tools_keep_legacy_memory_fallback():
    memory_data = {
        "project_profile": {
            "name": "legacy",
            "description": "旧记忆数据",
            "architecture_style": "分层",
            "tech_stack": {"languages": ["Python"]},
        },
        "terminology": [{"term": "旧术语", "definition": "定义"}],
        "modules": [{"name": "legacy_mod", "responsibility": "旧模块"}],
    }
    assert (await GetProjectProfileTool(memory_data=memory_data).execute()).success
    assert (await GetTerminologyTool(memory_data=memory_data).execute()).success
    assert (await ListModulesTool(memory_data=memory_data).execute()).success
    result = await ReadModuleSummaryTool(memory_data=memory_data).execute(module_name="legacy_mod")
    assert result.success and "旧模块" in result.data
    # 兼容旧构造签名（无 knowledge_client / 无 memory_data）
    old = GetProjectProfileTool()
    assert old.memory_data is None
    assert (await old.execute()).success is False
