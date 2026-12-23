"""HTTP 客户端 — 封装对下游服务的调用。"""

from __future__ import annotations

import logging
import os

import httpx

from reqradar.infrastructure.knowledge import (
    KnowledgeServiceClient,
    build_service_principal,
)
from reqradar.kernel.observability import get_request_id, get_trace_id
from reqradar.knowledge_svc.application.principal import PrincipalContext

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 30.0

_LEGACY_TYPES = {
    "glossary": "Glossary",
    "module_profile": "ModuleProfile",
    "constraint": "Constraint",
    "decision": "Decision",
    "risk": "Risk",
    "requirement": "Requirement",
    "incident": "Incident",
    "project_profile": "ProjectProfile",
    "pattern": "ProjectProfile",
    "code_snippet": "CodeSnippet",
    "solution": "Solution",
    "design_intent": "DesignIntent",
    "pitfall": "Pitfall",
}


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
    return list(dict.fromkeys(_LEGACY_TYPES.get(v, v) for v in raw))


class ServiceClient:
    """下游服务 HTTP 客户端。"""

    def __init__(self) -> None:
        self._internal_key = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
        self._cognitive_rt_url = os.environ.get("COGNITIVE_RT_URL", "http://localhost:8002")
        self._index_url = os.environ.get("INDEX_SERVICE_URL", "http://localhost:8003")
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

    # ── Cognitive-RT ──────────────────────────────────
    async def get_sessions(
        self, project_id: str, status: str | None = None, limit: int = 20
    ) -> dict:
        client = await self._get_client()
        params: dict = {"project_id": project_id, "limit": limit}
        if status:
            params["status"] = status
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions",
            params=params,
            headers=self._trace_headers(),
        )
        return resp.json()

    async def get_session_detail(self, session_id: str) -> dict:
        client = await self._get_client()
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}",
            headers=self._trace_headers(),
        )
        return resp.json()

    async def get_evidence(
        self,
        session_id: str,
        evidence_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict:
        client = await self._get_client()
        params: dict = {"limit": limit}
        if offset:
            params["offset"] = offset
        if evidence_type:
            params["type"] = evidence_type
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/evidence",
            params=params,
            headers=self._trace_headers(),
        )
        return resp.json()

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
    ) -> dict:
        """调用 knowledge-service 混合检索（优先使用 MCP Key 绑定的 Principal）。"""
        effective_principal = principal or build_service_principal(
            actor_id="system:mcp",
            project_id=project_id,
            role="service",
            caller_service="integration-service",
        )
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
        """认知读取（MCP 工具）：聚合知识统计、画像、节点摘要与待审数量。"""
        stats = await self.get_knowledge_stats(principal, project_id)
        profile_node = None
        try:
            profile_data = await self._knowledge.get_profile(principal, project_id)
            profile_node = (
                profile_data.get("profile") if isinstance(profile_data, dict) else None
            )
        except Exception:  # noqa: BLE001 - 画像不可用降级
            profile_node = None
        pending_total = 0
        try:
            pending = await self._knowledge.list_pending(
                principal, params={"project_id": project_id, "limit": 1}
            )
            if isinstance(pending, dict):
                summary = pending.get("summary") if isinstance(pending.get("summary"), dict) else {}
                pending_total = int(summary.get("pending_total", pending.get("total", 0)) or 0)
        except Exception:  # noqa: BLE001
            pending_total = 0
        items: list[dict] = []
        try:
            listed = await self._knowledge.list_nodes(
                principal,
                params={"project_id": project_id, "status": "approved", "limit": 100},
            )
            raw_items = listed.get("items") if isinstance(listed, dict) else []
            items = [it for it in raw_items if isinstance(it, dict)]
        except Exception:  # noqa: BLE001
            items = []
        type_counts = {
            str(k): int(v or 0)
            for k, v in (
                stats.get("by_type").items() if isinstance(stats.get("by_type"), dict) else []
            )
        }
        by_freshness = {
            str(k): int(v or 0)
            for k, v in (
                stats.get("by_freshness").items()
                if isinstance(stats.get("by_freshness"), dict)
                else []
            )
        }
        stale_total = int(by_freshness.get("stale", 0) or 0)
        conflicted_total = int(by_freshness.get("conflicted", 0) or 0)

        def _status(item_count: int, stale_count: int, conflicted: int, has_scan: bool = False):
            if conflicted > 0:
                return "conflict"
            if stale_count > 0:
                return "stale"
            if item_count <= 0 and not has_scan:
                return "empty"
            if item_count <= 0 and has_scan:
                return "partial"
            return "ready"

        dim_defs = [
            ("identity", "Identity & Business Context"),
            ("domain", "Business Domain"),
            ("architecture", "Architecture"),
            ("technology", "Technology & Code"),
            ("data_integration", "Data & Integration"),
            ("governance", "Engineering Governance"),
            ("runtime_evolution", "Runtime & Evolution"),
        ]
        dimensions: list[dict] = []
        for key, label in dim_defs:
            if key == "identity":
                count = (
                    int(type_counts.get("ProjectProfile", 0) or 0)
                    + int(type_counts.get("Glossary", 0) or 0)
                    + int(type_counts.get("Requirement", 0) or 0)
                )
                status = _status(count, min(count, stale_total), 0)
            elif key == "domain":
                count = (
                    int(type_counts.get("Glossary", 0) or 0)
                    + int(type_counts.get("ModuleProfile", 0) or 0)
                    + int(type_counts.get("Constraint", 0) or 0)
                    + int(type_counts.get("Requirement", 0) or 0)
                )
                status = _status(count, min(count, stale_total), 0)
            elif key == "architecture":
                count = int(type_counts.get("ModuleProfile", 0) or 0) + int(
                    type_counts.get("Decision", 0) or 0
                )
                status = _status(count, 0, 0)
            elif key == "technology":
                count = int(type_counts.get("CodeSnippet", 0) or 0)
                status = _status(count, 0, 0)
            elif key == "data_integration":
                count = 0
                status = "empty"
            elif key == "governance":
                count = (
                    int(type_counts.get("Constraint", 0) or 0)
                    + int(type_counts.get("Decision", 0) or 0)
                    + int(type_counts.get("Risk", 0) or 0)
                )
                status = _status(count, min(count, stale_total), min(count, conflicted_total))
            else:
                count = (
                    sum(by_freshness.values())
                    + int(type_counts.get("Requirement", 0) or 0)
                )
                status = _status(count, stale_total, conflicted_total)
            if dimension and key != dimension:
                continue
            dimensions.append(
                {
                    "key": key,
                    "label": label,
                    "status": status,
                    "item_count": count,
                    "stale_count": min(count, stale_total) if key not in {"technology"} else 0,
                    "pending_count": 0,
                }
            )
        attention: list[dict] = []
        profile_present = bool(profile_node)
        if not profile_present:
            attention.append(
                {"kind": "profile_missing", "count": 1, "message": "尚未建立项目知识画像"}
            )
        if pending_total > 0:
            attention.append(
                {
                    "kind": "pending_reviews",
                    "count": pending_total,
                    "message": f"{pending_total} 个知识候选等待审批",
                }
            )
        if stale_total > 0:
            attention.append(
                {
                    "kind": "stale_knowledge",
                    "count": stale_total,
                    "message": f"{stale_total} 条知识已过期",
                }
            )
        if conflicted_total > 0:
            attention.append(
                {
                    "kind": "conflicts",
                    "count": conflicted_total,
                    "message": f"{conflicted_total} 条知识存在冲突",
                }
            )
        key_items = [
            {
                "node_id": str(item.get("node_id") or item.get("id") or ""),
                "node_type": str(item.get("type") or item.get("node_type") or ""),
                "title": str(item.get("title") or ""),
                "freshness": item.get("freshness") or "active",
            }
            for item in items[:12]
        ]
        return {
            "project_id": project_id,
            "level": level,
            "dimension": dimension,
            "profile_status": "present" if profile_present else "missing",
            "knowledge_total": int(stats.get("approved", stats.get("total", 0)) or 0),
            "pending_reviews": pending_total,
            "by_type": type_counts,
            "by_freshness": by_freshness,
            "dimensions": dimensions,
            "dimensions_ready": sum(1 for d in dimensions if d["status"] == "ready"),
            "attention": attention,
            "attention_count": len(attention),
            "key_items": key_items,
            "source_revisions": {},
            "index_status": "unknown",
        }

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

    # ── Output Service ────────────────────────────────
    async def get_latest_report(self, session_id: str) -> dict:
        client = await self._get_client()
        resp = await client.get(
            f"{self._output_url}/internal/v2/reports/{session_id}/latest",
            headers=self._trace_headers(),
        )
        return resp.json()

    async def get_report_content(self, task_id: str) -> dict:
        client = await self._get_client()
        resp = await client.get(
            f"{self._output_url}/internal/v2/reports/{task_id}/content",
            headers=self._trace_headers(),
        )
        return resp.json()
