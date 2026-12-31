"""HTTP 客户端 — 封装对下游服务的调用。"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 30.0
_REPORT_TIMEOUT = 120.0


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

    # ── Cognitive-RT ──────────────────────────────────

    async def create_session(
        self,
        project_id: str,
        requirement_text: str,
        config: dict | None,
        user_id: str,
        jwt: str | None = None,
    ) -> dict:
        """创建认知会话。"""
        client = await self._get_client()
        resp = await client.post(
            f"{self._cognitive_rt_url}/internal/v2/sessions",
            json={
                "project_id": project_id,
                "requirement_text": requirement_text,
                "config": config or {},
                "user_id": user_id,
            },
            headers=self._headers(jwt),
        )
        return resp.json()

    async def list_sessions(
        self,
        status: str | None = None,
        limit: int = 50,
        project_id: str | None = None,
        jwt: str | None = None,
        project_ids: list[str] | None = None,
    ) -> dict:
        """列出认知会话。"""
        client = await self._get_client()
        params: dict = {"limit": limit}
        if status:
            params["status"] = status
        if project_id:
            params["project_id"] = project_id
        if project_ids is not None:
            params["project_ids"] = list(project_ids)
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions",
            params=params,
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_session(self, session_id: str, jwt: str | None = None) -> dict:
        """查询会话状态。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def start_session(
        self,
        session_id: str,
        resume_from: int | None,
        requirement_text: str | None = None,
        config: dict | None = None,
        jwt: str | None = None,
    ) -> dict:
        """启动或恢复会话。"""
        client = await self._get_client()
        resp = await client.post(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/start",
            json={
                "resume_from": resume_from,
                "requirement_text": requirement_text,
                "config": config,
            },
            headers=self._headers(jwt),
        )
        return resp.json()

    async def cancel_session(self, session_id: str, jwt: str | None = None) -> dict:
        """取消会话。"""
        client = await self._get_client()
        resp = await client.post(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/cancel",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def create_checkpoint(self, session_id: str, jwt: str | None = None) -> dict:
        """手动触发检查点。"""
        client = await self._get_client()
        resp = await client.post(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/checkpoint",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_events(
        self,
        session_id: str,
        params: dict | None = None,
        jwt: str | None = None,
    ) -> dict:
        """查询会话事件流。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/events",
            params=params or {},
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_trace(
        self,
        session_id: str,
        params: dict | None = None,
        jwt: str | None = None,
    ) -> dict:
        """查询推理链 Trace。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/trace",
            params=params or {},
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_evidence(
        self,
        session_id: str,
        params: dict | None = None,
        jwt: str | None = None,
    ) -> dict:
        """查询会话证据列表。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/evidence",
            params=params or {},
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_evidence_detail(
        self,
        session_id: str,
        evidence_id: str,
        jwt: str | None = None,
    ) -> dict:
        """查询单条证据详情。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/evidence/{evidence_id}",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def verify_evidence(
        self,
        session_id: str,
        evidence_id: str,
        verified_by: str,
        jwt: str | None = None,
    ) -> dict:
        """验证证据。"""
        client = await self._get_client()
        resp = await client.post(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/evidence/{evidence_id}/verify",
            json={"verified_by": verified_by},
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_dimensions(self, session_id: str, jwt: str | None = None) -> dict:
        """查询维度评估状态。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/dimensions",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_checkpoints(
        self,
        session_id: str,
        params: dict | None = None,
        jwt: str | None = None,
    ) -> dict:
        """查询检查点版本链。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/checkpoints",
            params=params or {},
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_checkpoint_version(
        self,
        session_id: str,
        version: int,
        jwt: str | None = None,
    ) -> dict:
        """查询特定版本检查点。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/checkpoints/{version}",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def restore_checkpoint(
        self,
        session_id: str,
        version: int,
        jwt: str | None = None,
    ) -> dict:
        """从检查点恢复。"""
        client = await self._get_client()
        resp = await client.post(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/checkpoints/{version}/restore",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_session_wiki(
        self,
        session_id: str,
        jwt: str | None = None,
    ) -> dict:
        """只读查询 Session Runtime Wiki。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/wiki",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_session_wiki_revisions(
        self,
        session_id: str,
        jwt: str | None = None,
    ) -> dict:
        """只读查询 Session Runtime Wiki revision 快照列表。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/wiki/revisions",
            headers=self._headers(jwt),
        )
        return resp.json()

    # 知识域调用统一走 knowledge_proxy.KnowledgeServiceClient（不直连 index-service 旧 L3 路由）

    # ── Output Service ────────────────────────────────

    async def generate_report(
        self,
        session_id: str,
        template_id: str | None,
        output_format: str,
        jwt: str | None = None,
        *,
        triggered_by: str | None = None,
    ) -> dict:
        """请求生成报告。"""
        client = await self._get_client()
        resp = await client.post(
            f"{self._output_url}/internal/v2/reports/generate",
            json={
                "session_id": session_id,
                "template_id": template_id,
                "output_format": output_format,
                "triggered_by": triggered_by,
            },
            timeout=_REPORT_TIMEOUT,
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_report_status(self, task_id: str, jwt: str | None = None) -> dict:
        """查询报告生成状态。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._output_url}/internal/v2/reports/{task_id}/status",
            headers=self._headers(jwt),
        )
        return resp.json()

    async def get_report_content(self, task_id: str, jwt: str | None = None) -> dict:
        """获取报告正文。"""
        client = await self._get_client()
        resp = await client.get(
            f"{self._output_url}/internal/v2/reports/{task_id}/content",
            headers=self._headers(jwt),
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
