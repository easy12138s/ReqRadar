"""HTTP 客户端 — 封装对下游服务的调用。"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 30.0


async def _raise_for_status(response: httpx.Response) -> None:
    """httpx event hook：非 2xx 响应抛出 HTTPStatusError。

    先 aread() 确保响应体已读取到内存，使 _proxy_error 能访问 resp.text/resp.json()。
    """
    if response.status_code >= 400:
        await response.aread()
        response.raise_for_status()


class ServiceClient:
    """下游服务 HTTP 客户端。"""

    def __init__(self) -> None:
        self._internal_key = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
        self._auth_url = os.environ.get("AUTH_SERVICE_URL", "http://localhost:8001")
        self._cognitive_rt_url = os.environ.get("COGNITIVE_RT_URL", "http://localhost:8002")
        self._output_url = os.environ.get("OUTPUT_SERVICE_URL", "http://localhost:8004")
        self._integration_url = os.environ.get("INTEGRATION_SERVICE_URL", "http://localhost:8005")
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        """获取或创建 HTTP 客户端单例。

        通过 event_hooks 自动对非 2xx 响应调用 raise_for_status()，
        使 BFF 路由的 except httpx.HTTPStatusError 能正确捕获下游错误。
        """
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=_DEFAULT_TIMEOUT,
                headers={"X-Internal-API-Key": self._internal_key},
                event_hooks={"response": [_raise_for_status]},
            )
        return self._client

    async def close(self) -> None:
        """关闭 HTTP 客户端连接。"""
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    def _headers(self, jwt_token: str | None = None) -> dict[str, str]:
        """构建请求头，注入内部 API Key 和可选的 JWT。"""
        h: dict[str, str] = {"X-Internal-API-Key": self._internal_key}
        if jwt_token:
            h["Authorization"] = f"Bearer {jwt_token}"
        return h

    # ── Auth Service ──────────────────────────────────

    async def verify_token(self, token: str) -> dict:
        """验证 JWT Token。"""
        client = await self._get_client()
        resp = await client.post(
            f"{self._auth_url}/internal/v2/auth/verify",
            json={"token": token},
            headers=self._headers(),
        )
        return resp.json()

    # ── Integration Service (MCP) ───────────────────────

    async def create_mcp_key(
        self,
        name: str,
        scopes: list[str] | None = None,
        jwt: str | None = None,
        *,
        project_id: str | None = None,
        user_id: str | None = None,
        role: str = "dev",
    ) -> dict:
        """创建 MCP 访问密钥（绑定 user_id/project_id/role/scopes）。"""
        client = await self._get_client()
        resp = await client.post(
            f"{self._integration_url}/internal/v2/mcp/keys",
            json={
                "name": name,
                "scopes": scopes or ["read"],
                "project_id": project_id,
                "user_id": user_id,
                "role": role,
            },
            headers=self._headers(jwt),
        )
        return resp.json()

    async def list_mcp_keys(self, jwt: str | None = None) -> dict:
        """列出所有 MCP 密钥。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._integration_url}/internal/v2/mcp/keys",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def revoke_mcp_key(self, key_id: str, jwt: str | None = None) -> dict:
        """撤销 MCP 密钥。"""
        client = await self._get_client()
        resp = await client.post(
            f"{self._integration_url}/internal/v2/mcp/keys/{key_id}/revoke",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_mcp_audit(
        self,
        tool_name: str | None = None,
        key_id: str | None = None,
        limit: int = 100,
        jwt: str | None = None,
        *,
        offset: int = 0,
        outcome: str | None = None,
        status: str | None = None,
        request_id: str | None = None,
        q: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> dict:
        """查询 MCP 审计日志。"""
        client = await self._get_client()
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if tool_name:
            params["tool_name"] = tool_name
        if key_id:
            params["key_id"] = key_id
        if outcome:
            params["outcome"] = outcome
        if status:
            params["status"] = status
        if request_id:
            params["request_id"] = request_id
        if q:
            params["q"] = q
        if since:
            params["since"] = since
        if until:
            params["until"] = until
        resp = await client.get(
            f"{self._integration_url}/internal/v2/mcp/audit",
            params=params,
            headers=self._headers(jwt),
        )
        return resp.json()

    async def rotate_mcp_key(self, key_id: str, jwt: str | None = None) -> dict:
        """轮换 MCP 密钥。"""
        client = await self._get_client()
        resp = await client.post(
            f"{self._integration_url}/internal/v2/mcp/keys/{key_id}/rotate",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_mcp_tools(self, jwt: str | None = None) -> dict:
        """查询 MCP 工具目录。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._integration_url}/internal/v2/mcp/tools",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_mcp_monitor_overview(self, window: str = "1h", jwt: str | None = None) -> dict:
        """查询 MCP 概览监控。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._integration_url}/internal/v2/mcp/monitor/overview",
            params={"window": window},
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_mcp_monitor_search_performance(
        self, window: str = "1h", slow_limit: int = 20, jwt: str | None = None
    ) -> dict:
        """查询 MCP 检索性能统计。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._integration_url}/internal/v2/mcp/monitor/search-performance",
            params={"window": window, "slow_limit": slow_limit},
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_mcp_monitor_recent(self, limit: int = 20, jwt: str | None = None) -> dict:
        """查询最近 MCP 工具调用流水。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._integration_url}/internal/v2/mcp/monitor/recent",
            params={"limit": limit},
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_mcp_config(self, jwt: str | None = None) -> dict:
        """查询 MCP 运行时配置。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._integration_url}/internal/v2/mcp/config",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def restart_mcp_server(self, jwt: str | None = None) -> dict:
        """重启 MCP Server。"""
        client = await self._get_client()
        resp = await client.post(
            f"{self._integration_url}/internal/v2/mcp/restart",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def reload_llm_config(self, jwt: str | None = None) -> dict:
        """通知 cognitive-rt / output-service 从 system_configs 重新加载 LLM 配置。"""
        client = await self._get_client()
        results: dict[str, object] = {}
        for name, base_url in (
            ("cognitive-rt", self._cognitive_rt_url),
            ("output-service", self._output_url),
        ):
            try:
                resp = await client.post(
                    f"{base_url}/internal/v2/runtime/llm-config",
                    headers=self._headers(jwt),
                )
                results[name] = resp.json()
            except Exception as exc:  # noqa: BLE001 - 单服务失败不阻断设置保存
                logger.warning("LLM 配置热更新失败 (%s): %s", name, exc)
                results[name] = {"reloaded": False, "error": str(exc)}
        return results
