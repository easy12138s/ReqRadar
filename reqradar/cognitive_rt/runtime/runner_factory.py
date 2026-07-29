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
) -> tuple[AnalysisAgent, LiteLLMClient, ToolRegistry]:
    """创建 Runner 运行所需的三个核心组件。

    Args:
        repo_path: 项目源码路径（容器内绝对路径），注入到 ReadFileTool / SearchCodeTool。
                   为 None 时这些工具会返回明确错误，避免静默失败。

    Returns:
        (agent, llm_client, tool_registry) 三元组
    """
    config = config or {}
    depth = config.get("depth", "standard")

    # 创建 LLMClient
    llm_client = LiteLLMClient()

    # 创建 AnalysisAgent
    agent = AnalysisAgent(
        requirement_text=requirement_text,
        project_id=project_id,
        user_id=user_id,
        depth=depth,
    )

    # 创建 ToolRegistry 并注册所有已导出的内置工具
    registry = ToolRegistry()
    _register_builtin_tools(registry, repo_path=repo_path)

    logger.info(
        "Runner 组件创建完成: session_id=%s, tools=%d, depth=%s, repo_path=%s",
        session_id,
        len(registry.list_names()),
        depth,
        repo_path or "<none>",
    )

    return agent, llm_client, registry


def _register_builtin_tools(
    registry: ToolRegistry, repo_path: str | None = None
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
        SearchRequirementsTool,
    )

    safe_repo = repo_path or ""
    tools = [
        # 需要文件系统访问的工具：注入 repo_path
        SearchCodeTool(repo_path=safe_repo),
        ReadFileTool(repo_path=safe_repo),
        # 以下工具依赖暂未接入（需 index-service 提供图/记忆/向量数据），保留 None
        # 工具 execute 会返回明确错误，而非静默失败
        ReadModuleSummaryTool(),
        ListModulesTool(),
        SearchRequirementsTool(),
        GetDependenciesTool(),
        GetContributorsTool(),
        GetProjectProfileTool(),
        GetTerminologyTool(),
    ]

    for tool in tools:
        registry.register(tool)


def create_context_sources(
    index_service_url: str = "",
    internal_api_key: str = "",
) -> list:
    """创建 5 个 ContextSource 实例，注入 index-service 连接配置。

    Returns:
        5 个 ContextSource 实例列表
    """
    from reqradar.cognitive_rt.cognition.context_sources import (
        CodeGraphSource,
        GitHistorySource,
        ProjectMemorySource,
        UserMemorySource,
        VectorResultSource,
    )

    url = index_service_url or os.environ.get("INDEX_SERVICE_URL", "http://localhost:8003")
    key = internal_api_key or os.environ.get("INTERNAL_API_KEY", "")

    sources = [
        ProjectMemorySource(),
        UserMemorySource(),
        CodeGraphSource(),
        VectorResultSource(),
        GitHistorySource(),
    ]

    for src in sources:
        src.configure(service_url=url, internal_api_key=key)

    logger.info("Context Sources 创建完成: count=%d, service_url=%s", len(sources), url)
    return sources
