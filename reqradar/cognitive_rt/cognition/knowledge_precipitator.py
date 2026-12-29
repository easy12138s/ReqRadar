"""KnowledgePrecipitator — 分析结果 → 知识候选 → knowledge_outbox。

P2 适配（相对旧 L3 直写 index-service）：
- 不再直写 index-service/旧 RelationStore/旧 L3 表；
- 从 Evidence / Dimension / Report 提取 ReqRadar 本体候选（Glossary/Risk/
  Constraint/ModuleProfile/Decision/Incident 等），默认 `source.origin=analysis`；
- 与 Session 完成同库写入 `knowledge_outbox`（operation_id 幂等），best-effort 立即
  尝试投递；knowledge-service 不可用时保持 pending 由 OutboxWorker 重试，不丢候选；
- 候选最终进入 knowledge-service 待审队列（LAX 默认关闭，analysis 来源不自动通过）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from datetime import UTC, datetime
from typing import Any

from reqradar.infrastructure.knowledge import (
    KnowledgeServiceClient,
)
from reqradar.infrastructure.knowledge_outbox import (
    DEFAULT_MAX_RETRIES,
    claim_outbox_item,
    deliver_item,
    enqueue_outbox,
)
from reqradar.knowledge_svc.knowledge.schema import SchemaValidationError, validate_node

logger = logging.getLogger("reqradar.cognitive_rt.cognition.knowledge_precipitator")

_RISK_KEYWORDS = (
    "risk",
    "danger",
    "warning",
    "caution",
    "风险",
    "隐患",
    "警告",
    "注意",
    "谨慎",
    "危险",
    "警惕",
)
_INCIDENT_KEYWORDS = ("incident", "outage", "故障", "事故", "宕机", "中断", "不可用")
_SEVERITY_MAP = {
    "low": "low",
    "medium": "medium",
    "high": "high",
    "critical": "critical",
    "p0": "critical",
    "p1": "high",
    "p2": "medium",
    "p3": "low",
}
_CONFIDENCE_TO_FLOAT = {"high": 0.9, "medium": 0.6, "low": 0.3}


def _confidence_float(value: Any) -> float:
    if isinstance(value, (int, float)):
        return max(0.0, min(1.0, float(value)))
    return _CONFIDENCE_TO_FLOAT.get(str(value or "medium").lower(), 0.5)


def _severity(value: Any) -> str:
    return _SEVERITY_MAP.get(str(value or "").strip().lower(), "medium")


def _short_title(text: str, limit: int = 80) -> str:
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        return "分析候选知识"
    return cleaned if len(cleaned) <= limit else cleaned[:limit] + "…"


_CODE_FILE_EXTS = frozenset(
    {
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".go",
        ".rs",
        ".java",
        ".kt",
        ".vue",
        ".sql",
        ".sh",
        ".rb",
        ".php",
        ".c",
        ".cc",
        ".cpp",
        ".h",
        ".hpp",
        ".cs",
    }
)
_NON_CODE_SOURCE_PREFIXES = (
    "llm_extract:",
    "step:",
    "risk:",
    "doc:",
    "report:",
    "evidence:",
    "http://",
    "https://",
)


def _code_refs_from_evidence(
    ev: dict[str, Any], project_id: str, indexed_revision: str
) -> list[dict[str, Any]]:
    """代码证据在项目有 indexed_revision 时生成 source.code_refs；否则跳过不编造。"""
    if not indexed_revision or not project_id:
        return []
    raw = str(ev.get("source_uri") or ev.get("source") or "").strip()
    if not raw or raw.lower().startswith(_NON_CODE_SOURCE_PREFIXES):
        return []
    path = raw
    if ":" in raw and not raw.startswith("/"):
        head, tail = raw.split(":", 1)
        if tail.strip().isdigit():
            path = head
    path = path.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    path = path.lstrip("/")
    if not path or "://" in path:
        return []
    ext = ("." + path.rsplit(".", 1)[1].lower()) if "." in path.rsplit("/", 1)[-1] else ""
    ev_type = str(ev.get("type") or "").lower()
    if ext not in _CODE_FILE_EXTS and not (
        ev_type == "code" and ("/" in path or "." in path)
    ):
        return []
    return [
        {
            "source_id": f"repo:{project_id}",
            "repo_revision": indexed_revision,
            "file_path": path,
            "symbol_kind": "file",
        }
    ]


def _doc_refs_from_evidence(ev: dict[str, Any]) -> list[dict[str, Any]]:
    """从文档证据中提取 doc_refs；缺少 raw_context_id/content_hash 时跳过不编造。"""
    explicit = ev.get("doc_refs")
    refs: list[dict[str, Any]] = []
    if isinstance(explicit, list):
        for item in explicit:
            if isinstance(item, dict):
                refs.append(dict(item))
    single = ev.get("doc_ref")
    if isinstance(single, dict):
        refs.append(dict(single))
    raw_context_id = ev.get("raw_context_id")
    content_hash = ev.get("content_hash")
    if isinstance(raw_context_id, str) and raw_context_id.strip() and isinstance(content_hash, str) and content_hash.strip():
        ref: dict[str, Any] = {
            "raw_context_id": raw_context_id.strip(),
            "content_hash": content_hash.strip(),
        }
        for key in ("source_id", "document_id"):
            value = ev.get(key)
            if isinstance(value, str) and value.strip():
                ref[key] = value.strip()
        if isinstance(ev.get("chunk_id"), str) and ev.get("chunk_id").strip():
            ref["chunk_id"] = ev["chunk_id"].strip()
        if isinstance(ev.get("section_path"), str) and ev.get("section_path").strip():
            ref["section_path"] = ev["section_path"].strip()
        page_number = ev.get("page_number")
        if isinstance(page_number, int) and not isinstance(page_number, bool) and page_number >= 0:
            ref["page_number"] = page_number
        refs.append(ref)
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for ref in refs:
        key = (
            ref.get("raw_context_id"),
            ref.get("source_id"),
            ref.get("document_id"),
            ref.get("chunk_id"),
            ref.get("section_path"),
            ref.get("content_hash"),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(ref)
    return deduped


def _evidence_entry(ev: dict[str, Any], session_id: str, observed_at: str) -> dict[str, Any]:
    """构造长期证据摘要条目（附录 A.4 白名单字段）。"""
    source_uri = str(ev.get("source_uri") or ev.get("source") or "")
    display_name = str(
        ev.get("source_display_name")
        or ev.get("display_name")
        or (source_uri.rsplit("/", 1)[-1] if source_uri else "")
    )
    evidence_id = ev.get("id") if ev.get("id") is not None else ev.get("evidence_id")
    return {
        "evidence_id": evidence_id,
        "kind": str(ev.get("kind") or "session_evidence"),
        "type": str(ev.get("type") or ""),
        "source_uri": source_uri,
        "source_display_name": display_name,
        "excerpt": str(ev.get("content") or "")[:500],
        "observed_at": observed_at,
        "session_id": session_id,
        "source_revision": ev.get("source_revision"),
        "confidence": _confidence_float(ev.get("confidence")),
    }


def build_candidate_outbox_entries(
    candidates: list[dict[str, Any]], *, session_id: str
) -> list[tuple[str, dict[str, Any]]]:
    """把一次分析会话提取的候选知识聚合为确定性 outbox（按批次上限分片）。

    同一 session 的节点候选合并提交，避免每条候选生成一个待审批次；节点数超过
    单批上限时按节点+关系总数安全分片。关系只能引用同批次内节点，跨分片关系不生成。
    operation_id 由候选集合指纹生成，重复沉淀幂等；多分片仅追加分片后缀。
    """
    if not candidates:
        return []
    from reqradar.knowledge_svc.config import get_settings

    batch_limit = max(2, int(get_settings().MAX_ITEMS_PER_BATCH or 50))
    # 每个分片保留一半配额给关系边（星形关系最多 n-1 条），保证节点+边不超上限。
    nodes_per_chunk = max(1, batch_limit // 2)
    fingerprints: list[str] = []
    for candidate in candidates:
        fingerprints.append(
            hashlib.sha256(
                json.dumps(
                    {
                        "type": candidate["entity_type"],
                        "title": candidate["title"],
                        "content": candidate["content"],
                        "properties": candidate["properties"],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest()[:16]
        )
    hub_index = next(
        (
            idx
            for idx, candidate in enumerate(candidates)
            if candidate.get("entity_type") in {"Decision", "ModuleProfile"}
        ),
        0,
    )
    combined = hashlib.sha256(":".join(sorted(fingerprints)).encode("utf-8")).hexdigest()[:16]
    base_operation_id = f"analysis:{session_id}:{combined}"

    entries: list[tuple[str, dict[str, Any]]] = []
    for chunk_no, start in enumerate(range(0, len(candidates), nodes_per_chunk)):
        chunk = list(enumerate(candidates))[start : start + nodes_per_chunk]
        chunk_indexes = {idx for idx, _ in chunk}
        local_refs = {idx: f"cand-{offset}" for offset, (idx, _) in enumerate(chunk)}
        items: list[dict[str, Any]] = []
        for idx, candidate in chunk:
            items.append(
                {
                    "item_type": "node",
                    "action": "create",
                    "entity_type": candidate["entity_type"],
                    "payload": {
                        "ref": local_refs[idx],
                        "title": candidate["title"],
                        "content": candidate["content"],
                        "properties": candidate["properties"],
                        "tags": candidate["tags"],
                        "source": candidate["source"],
                    },
                }
            )
        if len(candidates) > 1:
            for idx, candidate in chunk:
                if idx == hub_index or hub_index not in chunk_indexes:
                    continue
                if len(items) >= batch_limit:
                    break
                items.append(
                    {
                        "item_type": "edge",
                        "action": "create",
                        "entity_type": "relates_to",
                        "payload": {
                            "from_ref": local_refs[idx],
                            "to_ref": local_refs[hub_index],
                            "properties": {
                                "relation_basis": "same_analysis_session",
                                "source_entity_type": candidate.get("entity_type"),
                            },
                        },
                    }
                )
        operation_id = base_operation_id if chunk_no == 0 else f"{base_operation_id}:p{chunk_no + 1}"
        entries.append((operation_id, {"batch_type": "submit_knowledge", "items": items}))
    return entries


async def enqueue_candidate_outbox(
    session: Any,
    candidates: list[dict[str, Any]],
    *,
    project_id: uuid.UUID | str,
    session_id: str | uuid.UUID | None,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> list[Any]:
    """在调用方事务内写入候选 outbox（不 commit；与 Session 完成共享事务）。"""
    if not candidates:
        return []
    pid = project_id if isinstance(project_id, uuid.UUID) else uuid.UUID(str(project_id))
    sid = str(session_id) if session_id is not None else ""
    items: list[Any] = []
    for operation_id, payload in build_candidate_outbox_entries(candidates, session_id=sid):
        item = await enqueue_outbox(
            session,
            project_id=pid,
            session_id=session_id,
            operation_id=operation_id,
            payload=payload,
            max_retries=max_retries,
        )
        items.append(item)
    return items


class KnowledgePrecipitator:
    """将分析结果提取为知识候选并通过 outbox 可靠提交 knowledge-service。"""

    def __init__(
        self,
        service_url: str | None = None,
        internal_api_key: str | None = None,
        relation_store: Any | None = None,  # 兼容旧构造签名，已不使用
        *,
        client: KnowledgeServiceClient | None = None,
        session_factory: Any | None = None,
        max_retries: int = DEFAULT_MAX_RETRIES,
        deliver_now: bool = True,
    ) -> None:
        self._service_url = (
            service_url
            or os.environ.get("KNOWLEDGE_SERVICE_URL")
            or "http://knowledge-service:8006"
        )
        self._owns_client = client is None
        self._client = client or KnowledgeServiceClient(
            service_id="cognitive-rt",
            base_url=self._service_url,
        )
        self._session_factory = session_factory
        self._max_retries = max(1, int(max_retries))
        self._deliver_now = deliver_now
        if relation_store is not None:
            logger.debug("KnowledgePrecipitator: relation_store 参数已废弃（P2 走 outbox）")

    async def close(self) -> None:
        if self._owns_client:
            await self._client.close()

    async def precipitate(
        self,
        project_id: str,
        session_id: str,
        agent_data: dict[str, Any],
        *,
        user_id: str | None = None,
    ) -> bool:
        """提取候选并写入 outbox；返回候选是否成功持久化（不因服务暂不可用丢候选）。"""
        candidates = self.extract_candidates(
            agent_data, project_id=project_id, session_id=session_id, user_id=user_id
        )
        if not candidates:
            logger.info("没有可沉淀的知识候选 (session=%s)", session_id)
            return True
        if self._session_factory is None:
            logger.warning("KnowledgePrecipitator: session_factory 未注入，无法写入 outbox")
            return False
        try:
            pid = uuid.UUID(str(project_id))
        except (ValueError, TypeError):
            logger.warning("KnowledgePrecipitator: 非法 project_id=%r，跳过沉淀", project_id)
            return False

        async with self._session_factory() as session:
            enqueued = await enqueue_candidate_outbox(
                session,
                candidates,
                project_id=pid,
                session_id=session_id,
                max_retries=self._max_retries,
            )
            await session.commit()

        delivered = 0
        retried = 0
        dead = 0
        if self._deliver_now:
            for item in enqueued:
                if item.status != "pending":
                    continue
                # 复用原子认领 CAS，避免与后台 OutboxWorker 重复投递同一行
                claimed = await claim_outbox_item(self._session_factory, item.id)
                if claimed is None:
                    continue
                try:
                    result = await deliver_item(self._session_factory, claimed, self._client)
                except Exception as exc:  # noqa: BLE001 - 投递失败留待 worker
                    logger.warning("outbox 立即投递异常，留待 worker 重试: %s", exc)
                    retried += 1
                    continue
                if result["status"] == "delivered":
                    delivered += 1
                elif result["status"] == "dead_letter":
                    dead += 1
                else:
                    retried += 1

        logger.info(
            "知识候选已写入 outbox: project_id=%s session_id=%s candidates=%d "
            "delivered=%d pending_retry=%d dead_letter=%d",
            project_id,
            session_id,
            len(candidates),
            delivered,
            retried,
            dead,
        )
        return True

    def extract_candidates(
        self,
        agent_data: dict[str, Any],
        *,
        project_id: str = "",
        session_id: str = "",
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """从 Agent 快照/最终报告中提取本体合规的候选节点。"""
        evidence_list = agent_data.get("evidence_list") or []
        report = agent_data.get("final_report_data") or agent_data.get("report_data") or {}
        indexed_revision = str(
            agent_data.get("project_indexed_revision") or agent_data.get("indexed_revision") or ""
        ).strip()
        observed_at = datetime.now(UTC).isoformat()
        candidates: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str]] = set()

        def add(
            entity_type: str,
            title: str,
            content: str,
            properties: dict[str, Any],
            *,
            tags: list[str],
            source: dict[str, Any],
        ) -> None:
            title = str(title or "").strip()
            content = str(content or "").strip()
            if not title or not content:
                return
            try:
                validate_node(entity_type, properties)
            except SchemaValidationError as exc:
                logger.debug("候选 %s 不合规，跳过: %s", entity_type, exc)
                return
            key = (entity_type, title, content)
            if key in seen:
                return
            seen.add(key)
            full_source = {
                "origin": "analysis",
                "project_id": project_id,
                "session_id": session_id or None,
                "created_by": f"system:analysis:{session_id}" if session_id else "system:analysis",
                **source,
            }
            if user_id:
                full_source.setdefault("requested_by", user_id)
            candidates.append(
                {
                    "entity_type": entity_type,
                    "title": title,
                    "content": content,
                    "properties": properties,
                    "tags": tags,
                    "source": full_source,
                }
            )

        # 1) Evidence: terms -> Glossary; analysis risk -> Risk; history incident -> Incident
        for ev in evidence_list:
            if not isinstance(ev, dict):
                continue
            ev_type = ev.get("type")
            content = str(ev.get("content") or "").strip()
            if not content:
                continue
            ev_source = {
                "evidence_id": ev.get("id"),
                "source_ref": f"evidence:{ev.get('id')}" if ev.get("id") else None,
                "confidence": _confidence_float(ev.get("confidence")),
                "evidence": [_evidence_entry(ev, session_id, observed_at)],
            }
            doc_refs = _doc_refs_from_evidence(ev)
            if doc_refs:
                ev_source["doc_refs"] = doc_refs
            code_refs = _code_refs_from_evidence(ev, project_id, indexed_revision)
            if code_refs:
                ev_source["code_refs"] = code_refs
            if ev_type == "term":
                term = ""
                definition = content
                for sep in (":", "："):
                    if sep in content:
                        left, right = content.split(sep, 1)
                        if left.strip() and right.strip():
                            term, definition = left.strip(), right.strip()
                        break
                if not term:
                    raw_source = str(ev.get("source") or "")
                    if raw_source.startswith("llm_extract:"):
                        term = raw_source.split(":", 1)[1].strip()
                if term and definition:
                    add(
                        "Glossary",
                        term,
                        content if ":" in content or "：" in content else f"{term}: {definition}",
                        {"term": term, "definition": definition},
                        tags=["analysis", "glossary"],
                        source=ev_source,
                    )
            elif ev_type == "analysis" and any(kw in content.lower() for kw in _RISK_KEYWORDS):
                add(
                    "Risk",
                    _short_title(content),
                    content,
                    {
                        "risk_description": content[:1000],
                        "severity": _severity(
                            {"high": "high", "medium": "medium", "low": "low"}.get(
                                str(ev.get("confidence") or "medium").lower(), "medium"
                            )
                        ),
                        "risk_type": "analysis",
                        "status": "open",
                    },
                    tags=["analysis", "risk"],
                    source=ev_source,
                )
            elif ev_type == "history" and any(kw in content.lower() for kw in _INCIDENT_KEYWORDS):
                add(
                    "Incident",
                    _short_title(content),
                    content,
                    {
                        "incident_type": "analysis_observed",
                        "severity": _severity(ev.get("confidence")),
                        "summary": content[:1000],
                    },
                    tags=["analysis", "incident"],
                    source=ev_source,
                )

        # 2) Dimension risk sufficient -> 风险维度证据作为 Risk 候选
        dimension_status = agent_data.get("dimension_status") or {}
        risk_dim = dimension_status.get("risk")
        risk_sufficient = (
            isinstance(risk_dim, dict) and risk_dim.get("status") == "sufficient"
        ) or risk_dim == "sufficient"
        if risk_sufficient:
            count = 0
            for ev in evidence_list:
                if not isinstance(ev, dict):
                    continue
                dims = ev.get("dimensions") or []
                if "risk" not in dims:
                    continue
                content = str(ev.get("content") or "").strip()
                if not content:
                    continue
                add(
                    "Risk",
                    _short_title(content),
                    content,
                    {
                        "risk_description": content[:1000],
                        "severity": _severity(
                            {"high": "high", "medium": "medium", "low": "low"}.get(
                                str(ev.get("confidence") or "medium").lower(), "medium"
                            )
                        ),
                        "risk_type": "dimension_risk",
                        "status": "open",
                    },
                    tags=["analysis", "risk"],
                    source={
                        "evidence_id": ev.get("id"),
                        "source_ref": f"evidence:{ev.get('id')}",
                        "confidence": _confidence_float(ev.get("confidence")),
                        "evidence": [_evidence_entry(ev, session_id, observed_at)],
                        **(
                            {"doc_refs": _doc_refs_from_evidence(ev)}
                            if _doc_refs_from_evidence(ev)
                            else {}
                        ),
                        **(
                            {
                                "code_refs": _code_refs_from_evidence(
                                    ev, project_id, indexed_revision
                                )
                            }
                            if _code_refs_from_evidence(ev, project_id, indexed_revision)
                            else {}
                        ),
                    },
                )
                count += 1
                if count >= 3:
                    break

        # 3) Final report: risks / constraints / modules / decisions
        report_source: dict[str, Any] = {
            "source_ref": f"report:{session_id}" if session_id else "report:analysis"
        }
        report_excerpt = ""
        if report:
            if isinstance(report, str):
                report_excerpt = report
            else:
                try:
                    report_excerpt = json.dumps(report, ensure_ascii=False, default=str)
                except (TypeError, ValueError):
                    report_excerpt = str(report)
            report_excerpt = report_excerpt[:500]
        if report_excerpt:
            report_source["evidence"] = [
                {
                    "kind": "report",
                    "source_uri": f"report:{session_id or 'analysis'}",
                    "excerpt": report_excerpt,
                    "observed_at": observed_at,
                    "session_id": session_id,
                }
            ]
        for term_item in report.get("terms") or []:
            domain = ""
            if isinstance(term_item, str):
                raw = term_item.strip()
                if not raw:
                    continue
                if ":" in raw or "：" in raw:
                    sep = ":" if ":" in raw else "："
                    term, definition = [part.strip() for part in raw.split(sep, 1)]
                else:
                    term, definition = raw, raw
            elif isinstance(term_item, dict):
                term = str(
                    term_item.get("term")
                    or term_item.get("name")
                    or term_item.get("title")
                    or ""
                ).strip()
                definition = str(
                    term_item.get("definition")
                    or term_item.get("description")
                    or term_item.get("content")
                    or ""
                ).strip()
                domain = str(term_item.get("domain") or "").strip()
            else:
                continue
            if not term or not definition:
                continue
            glossary_props: dict[str, Any] = {
                "term": term[:256],
                "definition": definition[:1000],
            }
            if domain:
                glossary_props["domain"] = domain[:100]
            add(
                "Glossary",
                _short_title(term),
                f"{term}: {definition}",
                glossary_props,
                tags=["analysis", "glossary"],
                source=report_source,
            )

        for r in report.get("risks") or []:
            if isinstance(r, str):
                desc, severity, mitigation = r, "medium", None
            elif isinstance(r, dict):
                desc = str(r.get("description") or r.get("risk") or r.get("title") or "").strip()
                severity = _severity(r.get("severity") or r.get("level"))
                mitigation = r.get("mitigation") or r.get("suggestion")
            else:
                continue
            if not desc:
                continue
            props: dict[str, Any] = {
                "risk_description": desc[:1000],
                "severity": severity,
                "risk_type": str(r.get("risk_type") or "analysis")
                if isinstance(r, dict)
                else "analysis",
                "status": "open",
            }
            if mitigation:
                props["mitigation"] = str(mitigation)
            add(
                "Risk",
                _short_title(desc),
                desc,
                props,
                tags=["analysis", "risk"],
                source=report_source,
            )

        for c in report.get("structured_constraints") or []:
            if isinstance(c, str):
                desc, ctype, scope = c, "project_rule", "project"
                rationale = None
                severity = "medium"
            elif isinstance(c, dict):
                desc = str(
                    c.get("description") or c.get("constraint") or c.get("text") or ""
                ).strip()
                ctype = str(c.get("constraint_type") or c.get("type") or "project_rule")
                scope = str(c.get("scope") or "project")
                rationale = c.get("rationale")
                severity = _severity(c.get("severity"))
            else:
                continue
            if not desc:
                continue
            props = {
                "constraint_type": ctype,
                "description": desc[:1000],
                "scope": scope,
                "severity": severity,
            }
            if rationale:
                props["rationale"] = str(rationale)
            add(
                "Constraint",
                _short_title(desc),
                desc,
                props,
                tags=["analysis", "constraint"],
                source=report_source,
            )

        for c in report.get("constraints") or []:
            if isinstance(c, str) and c.strip():
                add(
                    "Constraint",
                    _short_title(c),
                    c.strip(),
                    {
                        "constraint_type": "project_rule",
                        "description": c.strip()[:1000],
                        "scope": "project",
                        "severity": "medium",
                    },
                    tags=["analysis", "constraint"],
                    source=report_source,
                )

        for m in report.get("impact_modules") or []:
            if not isinstance(m, dict):
                continue
            relevance = str(m.get("relevance") or "").strip().lower()
            if relevance in ("low", "none", "ignored"):
                continue
            module_name = str(m.get("module") or m.get("path") or m.get("name") or "").strip()
            if not module_name:
                continue
            responsibility = str(
                m.get("relevance_reason")
                or m.get("reason")
                or m.get("responsibility")
                or f"涉及模块 {module_name}"
            ).strip()
            props = {
                "module_name": module_name[:256],
                "responsibility": responsibility[:1000],
                "module_kind": "business",
                "paths": [str(m.get("path"))] if m.get("path") else [module_name],
            }
            add(
                "ModuleProfile",
                _short_title(module_name),
                responsibility,
                props,
                tags=["analysis", "module"],
                source=report_source,
            )

        decision_summary = report.get("decision_summary") or {}
        decisions: list[Any] = []
        if isinstance(decision_summary, dict):
            decisions.extend(decision_summary.get("decisions") or [])
        decisions.extend(report.get("decision_highlights") or [])
        for d in decisions:
            if isinstance(d, str):
                decision_text = d.strip()
                d_id = ""
                context_text = (
                    str(decision_summary.get("summary") or "")
                    if isinstance(decision_summary, dict)
                    else ""
                )
            elif isinstance(d, dict):
                decision_text = str(
                    d.get("decision")
                    or d.get("description")
                    or d.get("text")
                    or d.get("summary")
                    or ""
                ).strip()
                d_id = str(d.get("id") or d.get("decision_id") or "")
                context_text = str(d.get("context") or d.get("rationale") or "")
            else:
                continue
            if not decision_text:
                continue
            if not d_id:
                digest = hashlib.sha256(f"{session_id}:{decision_text}".encode()).hexdigest()[:10]
                d_id = f"ANA-{digest}"
            props = {
                "decision_id": d_id,
                "decision": decision_text[:1000],
                "status": "proposed",
                "stage": "analysis",
            }
            if context_text:
                props["context"] = context_text[:1000]
            add(
                "Decision",
                _short_title(decision_text),
                decision_text,
                props,
                tags=["analysis", "decision"],
                source=report_source,
            )

        return candidates
