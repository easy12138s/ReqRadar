"""v1.3 生产工具执行器与 Project Wiki 快照检索回调。"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from sqlalchemy import select

from reqradar.cognitive_rt.cognition.tools.project_wiki import SearchProjectWikiTool
from reqradar.cognitive_rt.cognition.tools.registry import ToolRegistry
from reqradar.cognitive_rt.harness.tools import assert_tool_allowed
from reqradar.cognitive_rt.runtime.runner_factory import _register_builtin_tools
from reqradar.infrastructure.knowledge import build_service_principal
from reqradar.kernel.models import CognitiveSession, Project

logger = logging.getLogger("reqradar.cognitive_rt.runtime.run_tools")


def build_tool_executor(
    session_factory: Any,
    *,
    knowledge_client: Any | None,
    wiki_service_provider: Any,
):
    """按 Run 的生效工具集构建受控工具执行器（ToolRegistry 二次校验）。"""

    async def _tool_executor(
        name: str,
        args: dict[str, Any],
        effective_tools: list[str],
        *,
        run_id: str | None = None,
        session_id: str | None = None,
    ) -> Any:
        assert_tool_allowed(name, effective_tools)
        repo_path = None
        project_id = ""
        tool_user_id = "system:v13-runtime"
        if session_id:
            async with session_factory() as db:
                try:
                    sess = await db.get(CognitiveSession, UUID(str(session_id)))
                except Exception:  # noqa: BLE001
                    sess = None
                if sess is not None:
                    project_id = str(sess.project_id) if sess.project_id else ""
                    if sess.user_id:
                        tool_user_id = str(sess.user_id)
                    if sess.project_id:
                        project = await db.get(Project, sess.project_id)
                        repo_path = project.repo_path if project is not None else None
        wiki_service = wiki_service_provider() if callable(wiki_service_provider) else None
        registry = ToolRegistry(
            user_permissions={"read:code", "read:memory", "write:memory", "read:git", "read:history"}
        )
        _register_builtin_tools(
            registry,
            repo_path=repo_path,
            session_id=str(session_id or ""),
            project_id=project_id,
            user_id=tool_user_id,
            wiki_service=wiki_service,
            knowledge_client=knowledge_client,
            project_documents=[],
        )
        registry.register(
            SearchProjectWikiTool(
                session_id=str(session_id or ""),
                project_id=project_id,
                user_id=tool_user_id,
                knowledge_client=knowledge_client,
            )
        )
        registry.set_allowed_tools(effective_tools)
        result = await registry.execute_with_permissions(name, **dict(args or {}))
        if not result.success:
            raise RuntimeError(result.error or f"工具执行失败: {name}")
        return result.data

    return _tool_executor


def build_project_wiki_search(knowledge_client: Any | None):
    """创建 RunInputSnapshot 使用的 Project Wiki 检索回调（knowledge-service 非向量过滤查询）。"""

    async def _search(project_id: str, **kwargs: Any) -> dict[str, Any]:
        if knowledge_client is None or not project_id:
            return {"items": []}
        try:
            principal = build_service_principal(
                actor_id="system:run-input-snapshot",
                project_id=project_id,
                caller_service="cognitive-rt",
            )
            data = await knowledge_client.project_wiki_search(
                principal, project_id=project_id, limit=int(kwargs.get("limit") or 20)
            )
            return dict(data or {})
        except Exception as exc:  # noqa: BLE001 - 知识服务不可用时降级为空快照，不阻塞 Run
            logger.warning("Project Wiki 快照检索失败: project=%s error=%s", project_id, exc)
            return {"items": []}

    return _search
