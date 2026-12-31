"""Runner 工厂函数 — 统一创建 Agent/LLMClient/ToolRegistry。"""

from __future__ import annotations

import logging
import os

from reqradar.cognitive_rt.cognition.analysis_agent import AnalysisAgent
from reqradar.cognitive_rt.cognition.llm_client import LiteLLMClient
from reqradar.cognitive_rt.cognition.tools.registry import ToolRegistry

logger = logging.getLogger("reqradar.cognitive_rt.runtime.runner_factory")


def create_runner_components(
    session_id: str,
    requirement_text: str,
    project_id: str = "default",
    user_id: str = "system",
    config: dict | None = None,
    repo_path: str | None = None,
    llm_client: LiteLLMClient | None = None,
    wiki_service: object | None = None,
    knowledge_client: object | None = None,
    project_documents: list[dict] | None = None,
    task_agent_config: dict | None = None,
    template: dict | None = None,
    effective_tools: list[str] | None = None,
    assembler_version: str = "a1",
    run_type: str = "FULL_ANALYSIS",
) -> tuple[AnalysisAgent, LiteLLMClient | None, ToolRegistry]:
    """创建 Runner 运行所需的三个核心组件。

    Args:
        repo_path: 项目源码路径（容器内绝对路径），注入到 ReadFileTool / SearchCodeTool。
                   为 None 时这些工具会返回明确错误，避免静默失败。
        llm_client: 可选注入的 LLM 客户端；缺省时创建 LiteLLMClient。

    Returns:
        (agent, llm_client, tool_registry) 三元组
    """
    config = config or {}
    depth = config.get("depth", "standard")

    # 统一执行模式不创建旧 LiteLLMClient（由共享 Runtime 按配置调用 Adapter）；
    # LLM_EXECUTION_MODE=legacy 紧急回退时才创建旧客户端。
    execution_mode = os.environ.get("LLM_EXECUTION_MODE", "unified").strip().lower()
    if llm_client is not None:
        client = llm_client
    elif execution_mode == "legacy":
        client = LiteLLMClient()
    else:
        client = None

    # 创建 AnalysisAgent（v1.3: 接入 PromptAssembler / 冻结任务 Agent 配置与模板版本）
    from reqradar.cognitive_rt.prompts.assembler import PromptAssembler

    agent = AnalysisAgent(
        requirement_text=requirement_text,
        project_id=project_id,
        user_id=user_id,
        depth=depth,
    )
    agent.prompt_assembler = PromptAssembler()
    agent.task_agent_config = dict(
        task_agent_config
        or config.get("task_agent_config")
        or config.get("primary_agent_config")
        or {"system_prompt": str(config.get("system_prompt") or "")}
    )
    agent.template_frozen = template or config.get("template")
    agent.effective_tools = (
        list(effective_tools)
        if effective_tools is not None
        else (list(config["effective_tools"]) if isinstance(config.get("effective_tools"), list) else None)
    )
    agent.assembler_version = str(config.get("assembler_version") or assembler_version)
    agent.run_type = str(config.get("run_type") or run_type)
    agent.token_budget = int(config.get("token_budget") or 8000)

    # 当前内置工具均为只读工具，显式授予其所需权限；
    # ToolRegistry 自身默认权限要求保持不变。
    registry = ToolRegistry(
        user_permissions={
            "read:code",
            "read:memory",
            "write:memory",
            "read:git",
            "read:history",
        }
    )
    _register_builtin_tools(
        registry,
        repo_path=repo_path,
        session_id=session_id,
        project_id=project_id,
        user_id=user_id,
        wiki_service=wiki_service,
        knowledge_client=knowledge_client,
        project_documents=project_documents,
    )
    if agent.effective_tools is not None:
        registry.set_allowed_tools(agent.effective_tools)

    logger.info(
        "Runner 组件创建完成: session_id=%s, tools=%d, depth=%s, repo_path=%s",
        session_id,
        len(registry.list_names()),
        depth,
        repo_path or "<none>",
    )

    return agent, client, registry


def _register_builtin_tools(
    registry: ToolRegistry,
    repo_path: str | None = None,
    *,
    session_id: str = "",
    project_id: str = "",
    user_id: str = "",
    wiki_service: object | None = None,
    knowledge_client: object | None = None,
    project_documents: list[dict] | None = None,
) -> None:
    """注册所有已导出的内置工具。

    Args:
        repo_path: 项目源码路径，注入到需要访问文件系统的工具。
                   code_graph / memory_data / vector_store 暂留 None（需 index-service
                   提供额外接口），对应工具在 execute 时返回明确错误。
    """
    from reqradar.cognitive_rt.cognition.tools import (
        GetContributorsTool,
        GetDependenciesTool,
        GetProjectProfileTool,
        GetTerminologyTool,
        ListModulesTool,
        ReadFileTool,
        ReadModuleSummaryTool,
        SearchCodeTool,
        SearchGitHistoryTool,
        SearchRequirementsTool,
    )

    safe_repo = repo_path or ""
    knowledge_kwargs = {
        "knowledge_client": knowledge_client,
        "project_id": project_id,
        "session_id": session_id,
        "user_id": user_id,
    }
    tools = [
        # 需要文件系统访问的工具：注入 repo_path
        SearchCodeTool(repo_path=safe_repo),
        ReadFileTool(repo_path=safe_repo, documents=project_documents),
        # 长期知识读取统一走 knowledge-service（项目画像/模块/术语/需求/历史治理知识）
        ReadModuleSummaryTool(**knowledge_kwargs),
        ListModulesTool(**knowledge_kwargs),
        SearchRequirementsTool(**knowledge_kwargs),
        GetDependenciesTool(**knowledge_kwargs),
        GetContributorsTool(repo_path=safe_repo),
        GetProjectProfileTool(**knowledge_kwargs),
        GetTerminologyTool(**knowledge_kwargs),
        SearchGitHistoryTool(**knowledge_kwargs),
    ]
    from reqradar.cognitive_rt.cognition.tools.runtime_wiki import (
        PromoteWikiEntryTool,
        ReadRuntimeWikiTool,
        WriteRuntimeWikiTool,
    )

    tools.extend(
        [
            ReadRuntimeWikiTool(
                session_id=session_id,
                project_id=project_id,
                wiki_service=wiki_service,
            ),
            WriteRuntimeWikiTool(
                session_id=session_id,
                project_id=project_id,
                wiki_service=wiki_service,
            ),
            PromoteWikiEntryTool(
                session_id=session_id,
                project_id=project_id,
                wiki_service=wiki_service,
                knowledge_client=knowledge_client,
                actor_id=f"system:analysis:{session_id}" if session_id else None,
            ),
        ]
    )

    for tool in tools:
        registry.register(tool)
