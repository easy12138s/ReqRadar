"""knowledge-service 内部 HTTP 客户端（统一服务级签名 + PrincipalContext）。

所有调用方（api-service / cognitive-rt / integration-service）通过
本客户端访问 `/internal/v2/knowledge/*`，不直接 SQL 读写 knowledge schema。

- 服务凭据：优先读取 `KNOWLEDGE_SERVICE_CREDENTIALS` JSON（{service_id: secret}）；
  未配置时由 `INTERNAL_API_KEY` + service_id 派生（与 knowledge-service 一致）。
- 请求签名与短期 Principal token 由 `reqradar.knowledge_svc.application.internal_auth`
  统一实现，避免各服务各自手写 HMAC。
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.parse
import uuid
from typing import Any

import httpx

from reqradar.knowledge_svc.application.internal_auth import build_signed_headers
from reqradar.knowledge_svc.application.principal import PrincipalContext
from reqradar.knowledge_svc.config import Settings

API_PREFIX = "/internal/v2/knowledge"


class KnowledgeServiceError(Exception):
    """knowledge-service 返回错误或不可用。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 503,
        code: str = "KNOWLEDGE_UNAVAILABLE",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.details = details
        self.retryable = status_code >= 500 or status_code == 429 or status_code == 0


def _parse_service_credentials() -> dict[str, str]:
    raw = os.environ.get("KNOWLEDGE_SERVICE_CREDENTIALS", "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if v}


def resolve_service_credential(service_id: str) -> str:
    credentials = _parse_service_credentials()
    if service_id in credentials:
        return credentials[service_id]
    internal_key = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
    return hashlib.sha256(f"{internal_key}:{service_id}".encode()).hexdigest()


def build_user_principal(
    *,
    actor_id: str,
    project_id: str | uuid.UUID | None = None,
    role: str = "pm",
    read_only: bool = False,
    lax_mode: bool = False,
    display_name: str | None = None,
    key_id: str | None = None,
    request_id: str | None = None,
    project_scope: set[str] | frozenset[str] | None = None,
) -> PrincipalContext:
    """由 ReqRadar 用户身份构造 PrincipalContext（项目范围按需收窄）。"""
    scope: frozenset[uuid.UUID] | None
    if project_scope is not None:
        scope = frozenset(uuid.UUID(str(p)) for p in project_scope)
    elif project_id is not None:
        scope = frozenset({uuid.UUID(str(project_id))})
    else:
        scope = None if role == "admin" else frozenset()
    return PrincipalContext(
        actor_id=str(actor_id),
        role=role,
        project_scope=scope,
        read_only=read_only,
        lax_mode=lax_mode,
        display_name=display_name,
        caller_service="",
        key_id=key_id,
        request_id=request_id,
    )


def build_service_principal(
    *,
    actor_id: str = "system:knowledge-client",
    project_id: str | uuid.UUID | None = None,
    role: str = "service",
    caller_service: str = "cognitive-rt",
    key_id: str | None = None,
    request_id: str | None = None,
) -> PrincipalContext:
    scope = frozenset({uuid.UUID(str(project_id))}) if project_id is not None else frozenset()
    return PrincipalContext(
        actor_id=actor_id,
        role=role,
        project_scope=scope,
        caller_service=caller_service,
        key_id=key_id,
        request_id=request_id,
    )


class KnowledgeServiceClient:
    """knowledge-service 内部 API 客户端。"""

    def __init__(
        self,
        *,
        service_id: str,
        base_url: str | None = None,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        credential: str | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.service_id = service_id
        self.base_url = (
            base_url or os.environ.get("KNOWLEDGE_SERVICE_URL") or "http://knowledge-service:8006"
        ).rstrip("/")
        self._credential = credential or resolve_service_credential(service_id)
        self._settings = settings or Settings(
            KNOWLEDGE_SERVICE_CREDENTIALS={service_id: self._credential},
            KNOWLEDGE_TRUSTED_SERVICES=[service_id],
            INTERNAL_API_KEY=os.environ.get("INTERNAL_API_KEY", "dev-internal-key"),
            PRINCIPAL_TOKEN_TTL_SECONDS=int(os.environ.get("PRINCIPAL_TOKEN_TTL_SECONDS", "120")),
            INTERNAL_SIGNATURE_TOLERANCE_SECONDS=int(
                os.environ.get("INTERNAL_SIGNATURE_TOLERANCE_SECONDS", "300")
            ),
        )
        self._client = httpx.AsyncClient(timeout=timeout, transport=transport)

    async def close(self) -> None:
        await self._client.aclose()

    async def health(self) -> dict[str, Any]:
        try:
            resp = await self._client.get(f"{self.base_url}/health")
        except httpx.HTTPError as exc:
            raise KnowledgeServiceError(
                f"knowledge-service 不可用: {type(exc).__name__}",
                status_code=503,
                code="KNOWLEDGE_UNAVAILABLE",
            ) from exc
        return self._parse(resp)

    def _with_service(self, principal: PrincipalContext) -> PrincipalContext:
        if principal.caller_service == self.service_id:
            return principal
        return PrincipalContext(
            actor_id=principal.actor_id,
            role=principal.role,
            project_scope=principal.project_scope,
            read_only=principal.read_only,
            lax_mode=principal.lax_mode,
            display_name=principal.display_name,
            caller_service=self.service_id,
            key_id=principal.key_id,
            request_id=principal.request_id,
        )

    def _parse(self, resp: httpx.Response) -> Any:
        try:
            data = resp.json() if resp.content else {}
        except ValueError:
            data = {}
        if resp.status_code >= 400:
            err = data.get("error") if isinstance(data, dict) else None
            if isinstance(err, dict):
                code = str(err.get("code") or "KNOWLEDGE_ERROR")
                message = str(err.get("message") or f"knowledge-service HTTP {resp.status_code}")
                details = err.get("details")
            else:
                code = "KNOWLEDGE_ERROR"
                message = f"knowledge-service HTTP {resp.status_code}"
                details = None
            raise KnowledgeServiceError(
                message,
                status_code=resp.status_code,
                code=code,
                details=details if isinstance(details, dict) else None,
            )
        return data

    async def request(
        self,
        method: str,
        path: str,
        *,
        principal: PrincipalContext,
        payload: Any = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """发送签名请求；path 为 `/internal/v2/knowledge/...`（不含 query）。"""
        query = ""
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            if clean:
                query = urllib.parse.urlencode(clean, doseq=True)
        body = (
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if payload is not None
            else b""
        )
        headers = build_signed_headers(
            self._with_service(principal),
            method=method,
            path=path,
            query=query,
            body=body,
            service_id=self.service_id,
            credential=self._credential,
            settings=self._settings,
        )
        if payload is not None:
            headers["Content-Type"] = "application/json"
        try:
            from reqradar.kernel.observability import get_request_id, get_trace_id

            if get_request_id() and "X-Request-Id" not in headers:
                headers["X-Request-Id"] = get_request_id()
            if get_trace_id():
                headers["X-Trace-Id"] = get_trace_id()
        except Exception:  # noqa: BLE001
            pass
        url = f"{self.base_url}{path}" + (f"?{query}" if query else "")
        try:
            resp = await self._client.request(
                method,
                url,
                headers=headers,
                content=body if payload is not None else None,
                timeout=timeout,
            )
        except httpx.TimeoutException as exc:
            raise KnowledgeServiceError(
                "knowledge-service 请求超时",
                status_code=503,
                code="KNOWLEDGE_TIMEOUT",
            ) from exc
        except httpx.HTTPError as exc:
            raise KnowledgeServiceError(
                f"knowledge-service 不可用: {type(exc).__name__}",
                status_code=503,
                code="KNOWLEDGE_UNAVAILABLE",
            ) from exc
        return self._parse(resp)

    # ── v1.3 Project Wiki / Nomination / Consumption ─────────

    async def project_wiki_upsert(self, principal: PrincipalContext, **payload: Any) -> Any:
        return await self.request(
            "PUT", "/internal/v2/knowledge/wiki/entries", principal=principal, payload=payload
        )

    async def project_wiki_search(self, principal: PrincipalContext, **payload: Any) -> Any:
        return await self.request(
            "POST", "/internal/v2/knowledge/wiki/search", principal=principal, payload=payload
        )

    async def project_wiki_revisions(self, principal: PrincipalContext, entry_id: str, project_id: str) -> Any:
        return await self.request(
            "GET", f"/internal/v2/knowledge/wiki/entries/{entry_id}/revisions",
            principal=principal, params={"project_id": project_id},
        )

    async def create_nomination(self, principal: PrincipalContext, **payload: Any) -> Any:
        return await self.request(
            "POST", "/internal/v2/knowledge/nominations", principal=principal, payload=payload
        )

    async def list_nominations(self, principal: PrincipalContext, project_id: str, **params: Any) -> Any:
        return await self.request(
            "GET", "/internal/v2/knowledge/nominations", principal=principal,
            params={"project_id": project_id, **params},
        )

    async def submit_nomination(self, principal: PrincipalContext, nomination_id: str, **payload: Any) -> Any:
        return await self.request(
            "POST", f"/internal/v2/knowledge/nominations/{nomination_id}/submit",
            principal=principal, payload=payload,
        )

    async def update_nomination_processing(
        self, principal: PrincipalContext, nomination_id: str, *, stage: str, status: str,
        error: str | None = None, approval_batch_id: str | None = None,
    ) -> Any:
        return await self.request(
            "POST", f"/internal/v2/knowledge/nominations/{nomination_id}/processing",
            principal=principal,
            payload={"stage": stage, "status": status, "error": error, "approval_batch_id": approval_batch_id},
        )

    async def record_consumption(self, principal: PrincipalContext, **payload: Any) -> Any:
        return await self.request(
            "POST", "/internal/v2/knowledge/consumption", principal=principal, payload=payload
        )

    # ── 便捷 API ──────────────────────────────────────────────

    async def search(
        self,
        principal: PrincipalContext,
        project_id: str,
        query: str,
        *,
        node_types: list[str] | None = None,
        tags: list[str] | None = None,
        tags_op: str = "all",
        freshness: str | None = None,
        confidence_min: float | None = None,
        top_k: int = 10,
        min_score: float | None = None,
        match_mode: str = "all",
        fields: list[str] | None = None,
        include_full_content: bool = False,
        skip_rerank: bool = False,
        semantic_tags: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "project_id": project_id,
            "query": query,
            "top_k": top_k,
            "tags_op": tags_op,
            "match_mode": match_mode,
            "semantic_tags": semantic_tags,
        }
        if node_types:
            payload["node_types"] = node_types
        if tags:
            payload["tags"] = tags
        if freshness is not None:
            payload["freshness"] = freshness
        if confidence_min is not None:
            payload["confidence_min"] = confidence_min
        if min_score is not None:
            payload["min_score"] = min_score
        if fields is not None:
            payload["fields"] = fields
        if include_full_content:
            payload["include_full_content"] = True
        if skip_rerank:
            payload["skip_rerank"] = True
        return await self.request(
            "POST", f"{API_PREFIX}/search", principal=principal, payload=payload
        )

    async def submit(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        operation_id: str,
        items: list[dict[str, Any]],
        batch_type: str = "submit_knowledge",
        submission_id: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "project_id": project_id,
            "batch_type": batch_type,
            "operation_id": operation_id,
            "items": items,
        }
        if submission_id:
            payload["submission_id"] = submission_id
        return await self.request(
            "POST", f"{API_PREFIX}/submit", principal=principal, payload=payload
        )

    async def get_node(self, principal: PrincipalContext, node_id: str) -> dict[str, Any]:
        return await self.request("GET", f"{API_PREFIX}/nodes/{node_id}", principal=principal)

    async def list_node_revisions(
        self,
        principal: PrincipalContext,
        node_id: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/nodes/{node_id}/revisions",
            principal=principal,
            params={"limit": limit, "offset": offset},
        )

    async def get_node_revision(
        self, principal: PrincipalContext, node_id: str, version: int
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/nodes/{node_id}/revisions/{int(version)}",
            principal=principal,
        )

    async def restore_node_revision(
        self,
        principal: PrincipalContext,
        node_id: str,
        *,
        version: int,
        operation_id: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"version": int(version)}
        if operation_id:
            payload["operation_id"] = operation_id
        return await self.request(
            "POST",
            f"{API_PREFIX}/nodes/{node_id}/restore",
            principal=principal,
            payload=payload,
        )

    async def archive_project_knowledge(
        self,
        principal: PrincipalContext,
        project_id: str,
        *,
        reason: str = "project_deleted",
    ) -> dict[str, Any]:
        return await self.request(
            "POST",
            f"{API_PREFIX}/projects/{project_id}/archive",
            principal=principal,
            params={"reason": reason},
        )

    async def wiki_references(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        session_id: str,
        wiki_revision: int,
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/wiki-references",
            principal=principal,
            params={
                "project_id": project_id,
                "session_id": session_id,
                "wiki_revision": wiki_revision,
            },
        )

    async def list_nodes(
        self, principal: PrincipalContext, *, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return await self.request("GET", f"{API_PREFIX}/nodes", principal=principal, params=params)

    async def archive_node(
        self,
        principal: PrincipalContext,
        node_id: str,
        reason: str | None = None,
        freshness: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if reason:
            params["reason"] = reason
        if freshness:
            params["freshness"] = freshness
        return await self.request(
            "POST",
            f"{API_PREFIX}/nodes/{node_id}/archive",
            principal=principal,
            params=params or None,
        )

    async def verify_node(
        self, principal: PrincipalContext, node_id: str, note: str | None = None
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if note:
            payload["note"] = note
        return await self.request(
            "POST",
            f"{API_PREFIX}/nodes/{node_id}/verify",
            principal=principal,
            payload=payload,
        )

    async def recompute_governance(
        self,
        principal: PrincipalContext,
        project_id: str,
        *,
        dry_run: bool = False,
        limit: int = 500,
    ) -> dict[str, Any]:
        return await self.request(
            "POST",
            f"{API_PREFIX}/projects/{project_id}/governance/recompute",
            principal=principal,
            payload={"dry_run": dry_run, "limit": limit},
        )

    async def stats(self, principal: PrincipalContext, project_id: str) -> dict[str, Any]:
        return await self.request(
            "GET", f"{API_PREFIX}/stats", principal=principal, params={"project_id": project_id}
        )

    async def stats_batch(
        self, principal: PrincipalContext, project_ids: list[str]
    ) -> dict[str, Any]:
        return await self.request(
            "POST",
            f"{API_PREFIX}/stats/batch",
            principal=principal,
            payload={"project_ids": project_ids},
        )

    async def knowledge_topics(
        self,
        principal: PrincipalContext,
        *,
        project_ids: list[str] | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/stats/topics",
            principal=principal,
            params={"project_ids": project_ids, "limit": limit},
        )

    async def get_profiles_batch(
        self, principal: PrincipalContext, project_ids: list[str]
    ) -> dict[str, Any]:
        return await self.request(
            "POST",
            f"{API_PREFIX}/profiles/batch",
            principal=principal,
            payload={"project_ids": project_ids},
        )

    async def get_overview(self, principal: PrincipalContext, project_id: str) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/overview",
            principal=principal,
            params={"project_id": project_id},
        )

    async def create_watermark(
        self,
        principal: PrincipalContext,
        project_id: str,
        *,
        label: str,
        source_revisions: dict[str, str] | None = None,
        indexed_revision: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "label": label,
            "source_revisions": source_revisions or {},
        }
        if indexed_revision is not None:
            payload["indexed_revision"] = indexed_revision
        return await self.request(
            "POST",
            f"{API_PREFIX}/projects/{project_id}/watermarks",
            principal=principal,
            payload=payload,
        )

    async def list_watermarks(
        self,
        principal: PrincipalContext,
        project_id: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/projects/{project_id}/watermarks",
            principal=principal,
            params={"limit": limit, "offset": offset},
        )

    async def diff_watermarks(
        self,
        principal: PrincipalContext,
        project_id: str,
        *,
        from_id: str,
        to_id: str | None = "latest",
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/projects/{project_id}/changes",
            principal=principal,
            params={"from": from_id, "to": to_id or "latest"},
        )

    async def reconcile_freshness(
        self,
        principal: PrincipalContext,
        project_id: str,
        source_revisions: dict[str, str],
        dry_run: bool = False,
        limit: int = 500,
    ) -> dict[str, Any]:
        return await self.request(
            "POST",
            f"{API_PREFIX}/projects/{project_id}/freshness/reconcile",
            principal=principal,
            payload={
                "source_revisions": source_revisions,
                "dry_run": dry_run,
                "limit": limit,
            },
        )

    async def get_batch(self, principal: PrincipalContext, batch_id: str) -> dict[str, Any]:
        return await self.request("GET", f"{API_PREFIX}/batches/{batch_id}", principal=principal)

    async def get_batch_by_operation(
        self, principal: PrincipalContext, project_id: str, operation_id: str
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/batches/by-operation/{urllib.parse.quote(str(operation_id), safe='')}",
            principal=principal,
            params={"project_id": project_id},
        )

    async def list_pending(
        self, principal: PrincipalContext, *, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return await self.request(
            "GET", f"{API_PREFIX}/pending", principal=principal, params=params
        )

    async def approve(
        self, principal: PrincipalContext, batch_id: str, review_comment: str | None = None
    ) -> dict[str, Any]:
        return await self.request(
            "POST",
            f"{API_PREFIX}/batches/{batch_id}/approve",
            principal=principal,
            payload={"review_comment": review_comment},
        )

    async def reject(
        self, principal: PrincipalContext, batch_id: str, review_comment: str
    ) -> dict[str, Any]:
        return await self.request(
            "POST",
            f"{API_PREFIX}/batches/{batch_id}/reject",
            principal=principal,
            payload={"review_comment": review_comment},
        )

    async def auto_process(self, principal: PrincipalContext, batch_id: str) -> dict[str, Any]:
        return await self.request(
            "POST", f"{API_PREFIX}/batches/{batch_id}/auto-process", principal=principal
        )

    async def process_submission(
        self,
        principal: PrincipalContext,
        submission_id: str,
        *,
        action: str,
        review_comment: str | None = None,
        batch_ids: list[str] | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"action": action, "limit": limit}
        if review_comment is not None:
            payload["review_comment"] = review_comment
        if batch_ids:
            payload["batch_ids"] = batch_ids
        return await self.request(
            "POST",
            f"{API_PREFIX}/batches/submission/{submission_id}/process",
            principal=principal,
            payload=payload,
        )

    async def process_batch_ids(
        self,
        principal: PrincipalContext,
        *,
        action: str,
        batch_ids: list[str],
        review_comment: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "action": action,
            "batch_ids": batch_ids,
            "limit": limit,
        }
        if review_comment is not None:
            payload["review_comment"] = review_comment
        return await self.request(
            "POST",
            f"{API_PREFIX}/batches/process",
            principal=principal,
            payload=payload,
        )

    async def graph_overview(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        node_types: list[str] | None = None,
        status: str = "approved",
        freshness: str | None = None,
        q: str | None = None,
        limit: int = 300,
        offset: int = 0,
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/graph",
            principal=principal,
            params={
                "project_id": project_id,
                "node_types": node_types,
                "status": status,
                "freshness": freshness,
                "q": q,
                "limit": limit,
                "offset": offset,
            },
        )

    async def graph_explorer(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        status: str = "all",
        limit: int = 5000,
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/graph/explorer",
            principal=principal,
            params={"project_id": project_id, "status": status, "limit": limit},
        )

    async def graph_tree(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        status: str = "approved",
        q: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/graph/tree",
            principal=principal,
            params={
                "project_id": project_id,
                "status": status,
                "q": q,
                "limit": limit,
                "offset": offset,
            },
        )

    async def graph_neighbors(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        node_id: str,
        edge_type: str | None = None,
        depth: int = 1,
        limit: int = 100,
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/graph/neighbors",
            principal=principal,
            params={
                "project_id": project_id,
                "node_id": node_id,
                "edge_type": edge_type,
                "depth": depth,
                "limit": limit,
            },
        )

    async def graph_path(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        from_id: str,
        to_id: str,
        max_depth: int = 5,
        limit: int = 5,
        edge_type: str | None = None,
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/graph/path",
            principal=principal,
            params={
                "project_id": project_id,
                "from_id": from_id,
                "to_id": to_id,
                "max_depth": max_depth,
                "limit": limit,
                "edge_type": edge_type,
            },
        )

    async def graph_subgraph(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        node_id: str,
        depth: int = 2,
        max_nodes: int = 200,
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            f"{API_PREFIX}/graph/subgraph",
            principal=principal,
            params={
                "project_id": project_id,
                "node_id": node_id,
                "depth": depth,
                "max_nodes": max_nodes,
            },
        )

    async def graph_traverse(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        node_id: str,
        edge_types: list[str] | None = None,
        node_types: list[str] | None = None,
        depth: int = 2,
        limit: int = 100,
        barrier_node_types: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "project_id": project_id,
            "node_id": node_id,
            "depth": depth,
            "limit": limit,
        }
        if edge_types:
            payload["edge_types"] = edge_types
        if node_types:
            payload["node_types"] = node_types
        if barrier_node_types:
            payload["barrier_node_types"] = barrier_node_types
        return await self.request(
            "POST", f"{API_PREFIX}/graph/traverse", principal=principal, payload=payload
        )

    async def create_reindex(
        self,
        principal: PrincipalContext,
        *,
        project_id: str | None = None,
        node_ids: list[str] | None = None,
        batch_size: int | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if project_id is not None:
            payload["project_id"] = project_id
        if node_ids:
            payload["node_ids"] = node_ids
        if batch_size is not None:
            payload["batch_size"] = batch_size
        return await self.request(
            "POST", f"{API_PREFIX}/reindex", principal=principal, payload=payload
        )

    async def get_reindex(self, principal: PrincipalContext, task_id: str) -> dict[str, Any]:
        return await self.request("GET", f"{API_PREFIX}/reindex/{task_id}", principal=principal)

    async def list_reindex(
        self, principal: PrincipalContext, *, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return await self.request(
            "GET", f"{API_PREFIX}/reindex", principal=principal, params=params
        )

    async def query_audit(
        self, principal: PrincipalContext, *, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return await self.request("GET", f"{API_PREFIX}/audit", principal=principal, params=params)

    async def get_profile(self, principal: PrincipalContext, project_id: str) -> dict[str, Any]:
        return await self.request(
            "GET", f"{API_PREFIX}/profile", principal=principal, params={"project_id": project_id}
        )

    async def put_profile(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        operation_id: str,
        profile: dict[str, Any],
        tags: list[str] | None = None,
        title: str | None = None,
        content: str | None = None,
        source: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "project_id": project_id,
            "operation_id": operation_id,
            "name": profile.get("name"),
            "description": profile.get("description"),
            "tech_stack": profile.get("tech_stack"),
            "architecture": profile.get("architecture"),
        }
        for key in ("conventions", "team"):
            if profile.get(key) is not None:
                payload[key] = profile[key]
        if tags:
            payload["tags"] = tags
        if title:
            payload["title"] = title
        if content:
            payload["content"] = content
        if source:
            payload["source"] = source
        return await self.request(
            "PUT", f"{API_PREFIX}/profile", principal=principal, payload=payload
        )

    async def sync_requirement(
        self,
        principal: PrincipalContext,
        *,
        project_id: str,
        operation_id: str,
        external_id: str,
        requirement: dict[str, Any] | None = None,
        archived: bool = False,
        auto_approve: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "project_id": project_id,
            "operation_id": operation_id,
            "external_id": external_id,
            "archived": archived,
            "auto_approve": auto_approve,
        }
        if requirement:
            payload.update(requirement)
        return await self.request(
            "POST", f"{API_PREFIX}/requirements/sync", principal=principal, payload=payload
        )
