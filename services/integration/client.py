"""HTTP 客户端 — 封装对下游服务的调用。"""

from __future__ import annotations

import logging
import os
from urllib.parse import quote

import httpx

from reqradar.infrastructure.knowledge import (
    KnowledgeServiceClient,
    KnowledgeServiceError,
    build_service_principal,
)
from reqradar.kernel.observability import get_request_id, get_trace_id
from reqradar.knowledge_svc.application.principal import PrincipalContext
from reqradar.knowledge_svc.knowledge.registry import canonical_node_type

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 30.0


class ServiceClientError(Exception):
    """下游内部服务返回的非 2xx 错误（保留 code/status 供 MCP 统一错误结构使用）。"""

    def __init__(self, code: str, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

def canonical_knowledge_types(values: str | list[str] | None) -> list[str] | None:
    if values is None:
        return None
    raw = (
        [v.strip() for v in values.split(",") if v.strip()]
        if isinstance(values, str)
        else [str(v).strip() for v in values if str(v).strip()]
    )
    if not raw:
        return None
    return list(dict.fromkeys(canonical_node_type(v) for v in raw))


class ServiceClient:
    """下游服务 HTTP 客户端。"""

    def __init__(self) -> None:
        self._internal_key = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
        self._api_service_url = os.environ.get("API_SERVICE_URL", "http://api-service:8000").rstrip(
            "/"
        )
        self._cognitive_rt_url = os.environ.get("COGNITIVE_RT_URL", "http://localhost:8002")
        self._output_url = os.environ.get("OUTPUT_SERVICE_URL", "http://localhost:8004")
        self._client: httpx.AsyncClient | None = None
        self._knowledge = KnowledgeServiceClient(service_id="integration-service")

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=_DEFAULT_TIMEOUT,
                headers={"X-Internal-API-Key": self._internal_key},
            )
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
        await self._knowledge.close()

    @staticmethod
    def _trace_headers() -> dict[str, str]:
        headers: dict[str, str] = {}
        request_id = get_request_id()
        trace_id = get_trace_id()
        if request_id:
            headers["X-Request-Id"] = request_id
        if trace_id:
            headers["X-Trace-Id"] = trace_id
        return headers

    @staticmethod
    def _json_or_error(resp: httpx.Response) -> dict:
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code >= 400:
            detail = data.get("detail") if isinstance(data, dict) else None
            error: dict = {}
            if isinstance(detail, dict) and isinstance(detail.get("error"), dict):
                error = detail["error"]
            elif isinstance(detail, dict):
                error = detail
            code = str(
                error.get("code")
                or (data.get("code") if isinstance(data, dict) else "")
                or ""
            )
            message = str(
                error.get("message")
                or (detail if isinstance(detail, str) and detail else "")
                or resp.text
                or f"HTTP {resp.status_code}"
            )
            if resp.status_code == 404 and not code:
                code = "NOT_FOUND"
            raise ServiceClientError(
                code or "UPSTREAM_ERROR", message, status_code=resp.status_code
            )
        return data if isinstance(data, dict) else {}

    # ── Cognitive-RT (v1.3 领域 API + 签名 principal) ──────
    def _analysis_headers(
        self,
        principal: PrincipalContext | None,
        project_id: str | None,
        *,
        method: str = "GET",
        path: str = "/",
        idempotency_key: str | None = None,
    ) -> dict[str, str]:
        from uuid import uuid4

        from reqradar.cognitive_rt.domain.principal import sign_principal

        effective_project = str(project_id or "")
        if not effective_project and principal is not None and principal.project_scope:
            effective_project = str(next(iter(principal.project_scope)))
        actor_id = str(getattr(principal, "actor_id", "system:mcp") or "system:mcp")
        role = str(getattr(principal, "role", "service") or "service") if principal is not None else "service"
        if getattr(principal, "effective_read_only", False) or getattr(principal, "read_only", False):
            role = "viewer"
        is_admin = role == "admin"
        headers = sign_principal(
            user_id=actor_id,
            project_id=effective_project or "system",
            roles=["admin"] if is_admin else [role],
            request_id=str(getattr(principal, "request_id", "") or uuid4()),
            idempotency_key=idempotency_key,
            method=method,
            path=path,
            is_admin=is_admin,
        )
        headers.update(self._trace_headers())
        headers["X-Internal-API-Key"] = self._internal_key
        return headers

    async def get_sessions(
        self,
        project_id: str,
        status: str | None = None,
        limit: int = 20,
        *,
        principal: PrincipalContext | None = None,
    ) -> dict:
        client = await self._get_client()
        params: dict = {"project_id": project_id, "limit": limit}
        if status:
            params["status"] = status
        path = "/internal/v2/analysis/sessions"
        resp = await client.get(
            f"{self._cognitive_rt_url}{path}",
            params=params,
            headers=self._analysis_headers(principal, project_id, path=path),
        )
        return self._json_or_error(resp)

    async def get_session_detail(
        self,
        session_id: str,
        project_id: str | None = None,
        *,
        principal: PrincipalContext | None = None,
    ) -> dict:
        client = await self._get_client()
        path = f"/internal/v2/analysis/sessions/{session_id}"
        resp = await client.get(
            f"{self._cognitive_rt_url}{path}",
            headers=self._analysis_headers(principal, project_id, path=path),
        )
        return self._json_or_error(resp)

    async def get_evidence(
        self,
        session_id: str,
        evidence_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
        *,
        project_id: str | None = None,
        principal: PrincipalContext | None = None,
    ) -> dict:
        client = await self._get_client()
        params: dict = {"limit": limit}
        if offset:
            params["offset"] = offset
        if evidence_type:
            params["type"] = evidence_type
        path = f"/internal/v2/analysis/sessions/{session_id}/evidence"
        resp = await client.get(
            f"{self._cognitive_rt_url}{path}",
            params=params,
            headers=self._analysis_headers(principal, project_id, path=path),
        )
        return self._json_or_error(resp)

    async def list_session_artifacts(
        self,
        session_id: str,
        project_id: str | None = None,
        *,
        principal: PrincipalContext | None = None,
    ) -> dict:
        client = await self._get_client()
        path = f"/internal/v2/analysis/sessions/{session_id}/artifacts"
        resp = await client.get(
            f"{self._cognitive_rt_url}{path}",
            headers=self._analysis_headers(principal, project_id, path=path),
        )
        return self._json_or_error(resp)

    async def get_artifact_revision(
        self,
        revision_id: str,
        project_id: str | None = None,
        *,
        principal: PrincipalContext | None = None,
    ) -> dict:
        client = await self._get_client()
        path = f"/internal/v2/analysis/revisions/{revision_id}"
        resp = await client.get(
            f"{self._cognitive_rt_url}{path}",
            headers=self._analysis_headers(principal, project_id, path=path),
        )
        return self._json_or_error(resp)

    # ── Knowledge Service ─────────────────────────────
    async def query_knowledge(
        self,
        project_id: str,
        query: str,
        knowledge_types: str | list[str] | None = None,
        top_k: int = 10,
        *,
        principal: PrincipalContext | None = None,
        tags: list[str] | None = None,
        freshness: str | None = None,
        confidence_min: float | None = None,
        min_score: float | None = None,
        match_mode: str = "all",
        fields: list[str] | None = None,
        include_full_content: bool = False,
        skip_rerank: bool = False,
    ) -> dict:
        """调用 knowledge-service 混合检索（优先使用 MCP Key 绑定的 Principal）。"""
        effective_principal = principal or build_service_principal(
            actor_id="system:mcp",
            project_id=project_id,
            role="service",
            caller_service="integration-service",
        )
        try:
            return await self._knowledge.search(
                effective_principal,
                project_id,
                query,
                node_types=canonical_knowledge_types(knowledge_types),
                top_k=top_k,
                tags=tags,
                freshness=freshness,
                confidence_min=confidence_min,
                min_score=min_score,
                match_mode=match_mode,
                fields=fields,
                include_full_content=include_full_content,
                skip_rerank=skip_rerank,
            )
        except KnowledgeServiceError as exc:
            # 滚动升级兼容：旧版 knowledge-service 禁止 extra 字段（422）时降级重试。
            if exc.status_code == 422 and (include_full_content or skip_rerank):
                return await self._knowledge.search(
                    effective_principal,
                    project_id,
                    query,
                    node_types=canonical_knowledge_types(knowledge_types),
                    top_k=top_k,
                    tags=tags,
                    freshness=freshness,
                    confidence_min=confidence_min,
                    min_score=min_score,
                    match_mode=match_mode,
                    fields=fields,
                )
            raise

    async def get_knowledge_stats(self, principal: PrincipalContext, project_id: str) -> dict:
        return await self._knowledge.stats(principal, project_id)

    async def get_project_cognition(
        self,
        principal: PrincipalContext,
        project_id: str,
        *,
        level: str = "summary",
        dimension: str | None = None,
    ) -> dict:
        """调用 API service 内部认知读模型，保证 MCP 与 Web 使用同一聚合实现。

        MCP Key 绑定身份通过内部请求头透传，API service 校验内部 Key 后构造项目角色
        principal 并复用 cognition_view.build_cognition_view。
        """
        del level, dimension  # 预算裁剪/维度过滤由 MCP 工具层基于统一读模型完成
        client = await self._get_client()
        role = principal.role if principal.role in {"admin", "pm", "dev", "viewer"} else "dev"
        # HTTP header 只能安全承载 ASCII：对可能含中文的 display_name 做 percent-encoding，
        # API 内部端点按 UTF-8 percent-decoding 还原（避免 httpx UnicodeEncodeError）。
        headers = {
            **self._trace_headers(),
            "X-User-Id": principal.actor_id or "system:mcp",
            "X-User-Role": role,
            "X-User-Name": quote(principal.display_name or "", safe=""),
        }
        resp = await client.get(
            f"{self._api_service_url}/internal/v2/projects/{project_id}/cognition",
            headers=headers,
        )
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {}

    async def get_knowledge_node(self, principal: PrincipalContext, node_id: str) -> dict:
        return await self._knowledge.get_node(principal, node_id)

    async def graph_traverse(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        node_id: str,
        depth: int = 2,
        limit: int = 100,
        edge_types: list[str] | None = None,
        node_types: list[str] | None = None,
        barrier_node_types: list[str] | None = None,
    ) -> dict:
        return await self._knowledge.graph_traverse(
            principal,
            project_id=project_id,
            node_id=node_id,
            edge_types=edge_types,
            node_types=node_types,
            depth=depth,
            limit=limit,
            barrier_node_types=barrier_node_types,
        )

    async def list_knowledge(
        self,
        principal: PrincipalContext,
        project_id: str,
        *,
        params: dict | None = None,
    ) -> dict:
        query_params = {"project_id": project_id, **(params or {})}
        return await self._knowledge.list_nodes(principal, params=query_params)

    async def get_knowledge_context(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        node_id: str,
        depth: int = 2,
        limit: int = 20,
        edge_type: str | None = None,
    ) -> dict:
        return await self._knowledge.graph_neighbors(
            principal,
            project_id=project_id,
            node_id=node_id,
            edge_type=edge_type,
            depth=depth,
            limit=limit,
        )

    async def submit_knowledge(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        operation_id: str,
        items: list[dict],
        batch_type: str = "submit_knowledge",
    ) -> dict:
        return await self._knowledge.submit(
            principal,
            project_id=project_id,
            operation_id=operation_id,
            items=items,
            batch_type=batch_type,
        )

    async def get_knowledge_batch(self, principal: PrincipalContext, batch_id: str) -> dict:
        return await self._knowledge.get_batch(principal, batch_id)

    async def review_knowledge_batch(
        self,
        principal: PrincipalContext,
        batch_id: str,
        *,
        action: str,
        review_comment: str | None = None,
    ) -> dict:
        if action == "approve":
            return await self._knowledge.approve(principal, batch_id, review_comment=review_comment)
        return await self._knowledge.reject(
            principal, batch_id, review_comment=review_comment or ""
        )

    async def verify_knowledge_node(
        self,
        principal: PrincipalContext,
        node_id: str,
        *,
        note: str | None = None,
    ) -> dict:
        return await self._knowledge.verify_node(principal, node_id, note=note)

    async def list_submission_batches(
        self, principal: PrincipalContext, submission_id: str
    ) -> dict:
        return await self._knowledge.request(
            "GET",
            f"/internal/v2/knowledge/submissions/{submission_id}/batches",
            principal=principal,
        )

    async def get_batch_by_operation(
        self, principal: PrincipalContext, project_id: str, operation_id: str
    ) -> dict:
        return await self._knowledge.get_batch_by_operation(
            principal, project_id, operation_id
        )

    # Output Service 旧报告任务契约已下线；报告读取统一走 Artifact/Revision 领域 API。
