"""Context Pipeline 数据源适配器。

P2 适配：长期知识来源统一改为 knowledge-service 混合检索
（`POST /internal/v2/knowledge/search`），不再调用 index-service 旧
`/internal/v2/knowledge/query` 等 L3 路由；失败降级为空列表，不阻塞分析。

ContextItem 契约：
- `context_kind` / `source_name` / `content` / `metadata` / `token_count`
- `l3_confidence`：knowledge 节点 `confidence_score`（0~1），供 MEMORY 权重叠加
- `metadata["retrieval_score"]`：检索相关性（0~1），供 Score 阶段语义相似度
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
import uuid
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from reqradar.infrastructure.knowledge import (
    KnowledgeServiceClient,
    KnowledgeServiceError,
    build_service_principal,
)
from reqradar.kernel.types import ContextKind

logger = logging.getLogger("reqradar.cognitive_rt.cognition.context_sources")

DEFAULT_MIN_CONFIDENCE = float(os.environ.get("MIN_CONTEXT_CONFIDENCE", "0.6"))


class ContextItem:
    """上下文条目 — Pipeline 内部数据单元。"""

    def __init__(
        self,
        content: str,
        context_kind: ContextKind,
        source_name: str,
        metadata: dict | None = None,
        token_count: int = 0,
        timestamp: datetime | None = None,
        user_marked: bool = False,
        l3_confidence: float | None = None,
    ) -> None:
        self.item_id = f"ctx-{uuid4().hex[:12]}"
        self.content = content
        self.context_kind = context_kind
        self.source_name = source_name
        self.metadata = metadata or {}
        self.token_count = token_count or max(1, len(content) // 4)
        self.timestamp = timestamp or datetime.now(UTC)
        self.user_marked = user_marked
        self.l3_confidence = l3_confidence
        self.content_hash = hashlib.sha256(content.encode()).hexdigest()[:16]


class _KnowledgeSearchSource:
    """knowledge-service 混合检索上下文源基类。"""

    source_name: str = "KnowledgeSearchSource"
    context_kind: ContextKind = ContextKind.MEMORY
    default_node_types: tuple[str, ...] = ("ProjectProfile", "ModuleProfile", "Constraint")

    def __init__(
        self,
        *,
        client: KnowledgeServiceClient | None = None,
        node_types: tuple[str, ...] | list[str] | None = None,
        min_confidence: float | None = None,
        timeout: float = 5.0,
    ) -> None:
        self._client = client
        self._node_types = tuple(node_types or self.default_node_types)
        self._min_confidence = DEFAULT_MIN_CONFIDENCE if min_confidence is None else min_confidence
        self._service_url = os.environ.get("KNOWLEDGE_SERVICE_URL", "http://knowledge-service:8006")
        self._timeout = timeout

    def configure(
        self,
        service_url: str = "",
        internal_api_key: str = "",
        client: KnowledgeServiceClient | None = None,
    ) -> None:
        """兼容旧配置接口：注入 knowledge-service URL 或共享 client。"""
        if service_url:
            self._service_url = service_url
        if client is not None:
            self._client = client

    def supported_kind(self) -> ContextKind:
        return self.context_kind

    def is_available(self, project_id: str = "") -> bool:
        return bool(project_id)

    def _entries_to_items(
        self,
        entries: list[Any],
        *,
        max_items: int = 50,
        context_kind: str = "",
    ) -> list[ContextItem]:
        items: list[ContextItem] = []
        allowed_types = set(self._node_types)
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            node_type = str(entry.get("node_type") or "")
            if allowed_types and node_type and node_type not in allowed_types:
                continue
            title = str(entry.get("title") or "").strip()
            content = str(entry.get("content") or "").strip()
            text = (
                f"【{node_type}】{title}\n{content}".strip()
                if node_type
                else f"{title}\n{content}".strip()
            )
            if not text:
                continue
            score = entry.get("score")
            rank_score = entry.get("rank_score")
            retrieval_score = score if isinstance(score, (int, float)) else rank_score
            retrieval_score = (
                max(0.0, min(1.0, float(retrieval_score)))
                if isinstance(retrieval_score, (int, float))
                else 0.0
            )
            confidence = entry.get("confidence_score")
            l3_confidence = (
                max(0.0, min(1.0, float(confidence)))
                if isinstance(confidence, (int, float))
                else 0.7
            )
            metadata = {
                "type": node_type,
                "topic": title,
                "node_id": entry.get("node_id"),
                "node_type": node_type,
                "score": score,
                "vector_score": entry.get("vector_score"),
                "rank_score": rank_score,
                "rank_score_kind": entry.get("rank_score_kind"),
                "score_kind": entry.get("score_kind"),
                "vector_ready": entry.get("vector_ready"),
                "requirement_key": entry.get("requirement_key"),
                "source_doc": entry.get("source_doc"),
                "retrieval_score": retrieval_score,
                "confidence": l3_confidence,
                "source": "knowledge-service",
                "knowledge_source": self.source_name,
            }
            items.append(
                ContextItem(
                    content=text,
                    context_kind=self.context_kind,
                    source_name=self.source_name,
                    metadata=metadata,
                    token_count=max(1, len(text) // 4),
                    l3_confidence=l3_confidence,
                )
            )
        if context_kind:
            items = [i for i in items if i.context_kind.value == context_kind]
        return items[:max_items]

    async def collect(
        self,
        session_id: str,
        project_id: str,
        query: str,
        max_items: int = 50,
        context_kind: str = "",
    ) -> list[ContextItem]:
        start = time.monotonic()
        effective_query = (query or "").strip() or "项目背景 架构 模块 约束 术语 历史决策"
        try:
            uuid.UUID(str(project_id))
        except (ValueError, TypeError):
            logger.warning("%s: 非法 project_id=%r", self.source_name, project_id)
            return []

        owned = False
        client = self._client
        if client is None:
            client = KnowledgeServiceClient(
                service_id="cognitive-rt",
                base_url=self._service_url,
                timeout=self._timeout,
            )
            owned = True
        try:
            principal = build_service_principal(
                actor_id=f"system:context:{session_id or 'agent'}",
                project_id=project_id,
                role="service",
                caller_service="cognitive-rt",
                request_id=session_id or None,
            )
            data = await client.search(
                principal,
                str(project_id),
                effective_query,
                node_types=list(self._node_types),
                freshness="active",
                confidence_min=self._min_confidence,
                top_k=min(max(int(max_items), 1), 50),
            )
        except KnowledgeServiceError as exc:
            logger.warning(
                "%s: knowledge-service 检索失败，降级空结果: %s %s",
                self.source_name,
                exc.code,
                exc.message,
            )
            return []
        except Exception as exc:  # noqa: BLE001
            logger.warning("%s 收集失败，降级空结果: %s", self.source_name, exc)
            return []
        finally:
            if owned:
                await client.close()

        items = self._entries_to_items(
            list(data.get("fused") or []), max_items=max_items, context_kind=context_kind
        )
        duration_ms = int((time.monotonic() - start) * 1000)
        logger.info(
            "%s: collected %d items, duration_ms=%d",
            self.source_name,
            len(items),
            duration_ms,
        )
        return items


class ProjectMemorySource(_KnowledgeSearchSource):
    """项目长期知识画像/约束/决策/术语/风险上下文（knowledge-service 混合检索）。"""

    source_name = "ProjectMemorySource"
    context_kind = ContextKind.MEMORY
    default_node_types = (
        "ProjectProfile",
        "ModuleProfile",
        "Constraint",
        "Decision",
        "Glossary",
        "Risk",
        "Incident",
    )


class UserMemorySource(_KnowledgeSearchSource):
    """历史决策/术语知识（原用户记忆中的历史决策走 knowledge-service）。"""

    source_name = "UserMemorySource"
    context_kind = ContextKind.MEMORY
    default_node_types = ("Decision", "Glossary")


class ArchitectureDocSource(_KnowledgeSearchSource):
    """架构文档/画像/设计意图上下文（knowledge-service）。"""

    source_name = "ArchitectureDocSource"
    context_kind = ContextKind.ARCH_DOC
    default_node_types = (
        "ProjectProfile",
        "ModuleProfile",
        "Constraint",
        "DesignIntent",
        "Glossary",
    )


class CodeGraphSource(_KnowledgeSearchSource):
    """代码知识上下文（knowledge-service CodeSnippet/Solution/DesignIntent）。"""

    source_name = "CodeGraphSource"
    context_kind = ContextKind.SOURCE_CODE
    default_node_types = ("CodeSnippet", "Solution", "DesignIntent", "ModuleProfile")


class VectorResultSource(_KnowledgeSearchSource):
    """需求/方案语义检索上下文（knowledge-service）。"""

    source_name = "VectorResultSource"
    context_kind = ContextKind.REQUIREMENT
    default_node_types = ("Requirement", "Solution", "DesignIntent", "Constraint")


class GitHistorySource(_KnowledgeSearchSource):
    """历史事故/踩坑/决策上下文（knowledge-service）。"""

    source_name = "GitHistorySource"
    context_kind = ContextKind.GIT_HISTORY
    default_node_types = ("Incident", "Pitfall", "Decision")


async def collect_knowledge_group(
    sources: list[_KnowledgeSearchSource],
    *,
    session_id: str,
    project_id: str,
    query: str,
    max_items: list[int] | None = None,
) -> list[list[ContextItem]]:
    """把多个 knowledge 上下文源合并为一次按 union node_types 的检索。

    5 个来源并发触发 5 次 /search 会竞争 CPU embedding/rerank；合并后每次上下文刷新
    只发一次混合检索，再按各来源的 node_types 映射为各自 ContextKind（Pipeline 层按
    content hash 去重）。任何检索失败都降级为空结果，不阻塞分析。
    """
    if not sources:
        return []
    effective_query = (query or "").strip() or "项目背景 架构 模块 约束 术语 历史决策"
    limits = list(max_items or [50] * len(sources))
    if len(limits) < len(sources):
        limits.extend([50] * (len(sources) - len(limits)))
    try:
        uuid.UUID(str(project_id))
    except (ValueError, TypeError):
        logger.warning("collect_knowledge_group: 非法 project_id=%r", project_id)
        return [[] for _ in sources]

    first = sources[0]
    union_types: list[str] = []
    for source in sources:
        for node_type in source._node_types:
            if node_type not in union_types:
                union_types.append(node_type)
    min_confidence = min(source._min_confidence for source in sources)
    timeout = min(source._timeout for source in sources)

    owned = False
    client = first._client
    if client is None:
        client = KnowledgeServiceClient(
            service_id="cognitive-rt",
            base_url=first._service_url,
            timeout=timeout,
        )
        owned = True
    try:
        principal = build_service_principal(
            actor_id=f"system:context:{session_id or 'agent'}",
            project_id=project_id,
            role="service",
            caller_service="cognitive-rt",
            request_id=session_id or None,
        )
        data = await client.search(
            principal,
            str(project_id),
            effective_query,
            node_types=union_types,
            freshness="active",
            confidence_min=min_confidence,
            top_k=50,
        )
        entries = list(data.get("fused") or [])
    except KnowledgeServiceError as exc:
        logger.warning(
            "collect_knowledge_group: knowledge-service 检索失败，降级空结果: %s %s",
            exc.code,
            exc.message,
        )
        return [[] for _ in sources]
    except Exception as exc:  # noqa: BLE001
        logger.warning("collect_knowledge_group 收集失败，降级空结果: %s", exc)
        return [[] for _ in sources]
    finally:
        if owned:
            await client.close()

    results: list[list[ContextItem]] = []
    for source, limit in zip(sources, limits, strict=False):
        results.append(
            source._entries_to_items(entries, max_items=max(int(limit), 1), context_kind="")
        )
    logger.info(
        "collect_knowledge_group: sources=%d node_types=%d entries=%d",
        len(sources),
        len(union_types),
        len(entries),
    )
    return results
