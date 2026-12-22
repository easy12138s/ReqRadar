"""HTTP 客户端 — 封装对下游服务的调用。"""

from __future__ import annotations

import logging
import os

import httpx

from reqradar.infrastructure.knowledge import (
    KnowledgeServiceClient,
    build_service_principal,
)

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

    # ── Cognitive-RT ──────────────────────────────────
    async def get_sessions(
        self, project_id: str, status: str | None = None, limit: int = 20
    ) -> dict:
        client = await self._get_client()
        params: dict = {"project_id": project_id, "limit": limit}
        if status:
            params["status"] = status
        resp = await client.get(f"{self._cognitive_rt_url}/internal/v2/sessions", params=params)
        return resp.json()

    async def get_session_detail(self, session_id: str) -> dict:
        client = await self._get_client()
        resp = await client.get(f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}")
        return resp.json()

    async def get_evidence(
        self, session_id: str, evidence_type: str | None = None, limit: int = 50
    ) -> dict:
        client = await self._get_client()
        params: dict = {"limit": limit}
        if evidence_type:
            params["type"] = evidence_type
        resp = await client.get(
            f"{self._cognitive_rt_url}/internal/v2/sessions/{session_id}/evidence", params=params
        )
        return resp.json()

    # ── Knowledge Service ─────────────────────────────
    async def query_knowledge(
        self,
        project_id: str,
        query: str,
        knowledge_types: str | list[str] | None = None,
        top_k: int = 10,
    ) -> dict:
        """调用 knowledge-service 混合检索（服务级签名 Principal）。"""
        principal = build_service_principal(
            actor_id="system:mcp",
            project_id=project_id,
            role="service",
            caller_service="integration-service",
        )
        return await self._knowledge.search(
            principal,
            project_id,
            query,
            node_types=canonical_knowledge_types(knowledge_types),
            top_k=top_k,
        )

    # ── Output Service ────────────────────────────────
    async def get_latest_report(self, session_id: str) -> dict:
        client = await self._get_client()
        resp = await client.get(f"{self._output_url}/internal/v2/reports/{session_id}/latest")
        return resp.json()
