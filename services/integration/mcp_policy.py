"""FastMCP 工具可见性裁剪中间件（按 MCP Key scope/role）。"""

from __future__ import annotations

import logging
from typing import Any

from services.integration.mcp_identity import (
    get_current_access_key,
    tool_allowed_for_key,
)

logger = logging.getLogger(__name__)

try:
    from fastmcp.server.middleware import Middleware
except Exception:  # pragma: no cover - fastmcp 缺失时由调用方降级

    class Middleware:  # type: ignore[no-redef]
        pass


class MCPToolPolicyMiddleware(Middleware):
    """tools/list 时按当前 MCP Key 的 scope/role 过滤可见工具。"""

    async def on_list_tools(self, context: Any, call_next: Any) -> Any:
        tools = await call_next(context)
        key = get_current_access_key()
        if key is None:
            return []
        return [tool for tool in tools if tool_allowed_for_key(key, getattr(tool, "name", ""))]
