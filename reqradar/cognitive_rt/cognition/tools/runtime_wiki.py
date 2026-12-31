"""Runtime Wiki 工具 — Agent 当前 Session 工作记忆读写与显式知识提炼。"""

from __future__ import annotations

import json
import logging
from typing import Any

from reqradar.cognitive_rt.cognition.tools.base import BaseTool, ToolResult
from reqradar.cognitive_rt.runtime.wiki import (
    RuntimeWikiService,
    WikiError,
    WikiNotFoundError,
    WikiValidationError,
    build_wiki_promotion_item,
)

logger = logging.getLogger("reqradar.cognitive_rt.cognition.tools.runtime_wiki")


class ReadRuntimeWikiTool(BaseTool):
    name = "read_runtime_wiki"
    description = (
        "读取当前分析会话的 Runtime Wiki（工作记忆草稿/发现/待验证假设）。仅限当前会话/项目，只读。"
    )
    required_permissions = ["read:memory"]
    parameters_schema = {
        "name": "read_runtime_wiki",
        "description": description,
        "parameters": {
            "type": "object",
            "properties": {
                "section": {"type": "string"},
                "key": {"type": "string"},
                "keyword": {"type": "string"},
                "memory_type": {"type": "string", "enum": ["FACT", "DECISION", "FINDING", "ASSUMPTION", "EXPERIENCE"]},
                "status": {"type": "string", "enum": ["ACTIVE", "SUPERSEDED", "CONFLICTED", "ARCHIVED"]},
                "include_history": {"type": "boolean"},
                "min_confidence": {"type": "number"},
                "limit": {"type": "integer"},
            },
        },
    }

    def __init__(
        self,
        *,
        session_id: str,
        project_id: str,
        wiki_service: RuntimeWikiService | None = None,
    ) -> None:
        self.session_id = session_id
        self.project_id = project_id
        self.wiki_service = wiki_service

    async def execute(self, **kwargs) -> ToolResult:
        if self.wiki_service is None:
            return ToolResult(success=False, data="", error="Runtime Wiki service not configured")
        filters = {k: kwargs.get(k) for k in ("section", "key", "keyword", "memory_type", "status", "include_history", "min_confidence", "limit") if kwargs.get(k) not in (None, "", False)}
        try:
            if filters:
                hits = await self.wiki_service.search_entries(
                    self.session_id,
                    project_id=self.project_id,
                    section=kwargs.get("section"),
                    key=kwargs.get("key"),
                    keyword=kwargs.get("keyword"),
                    memory_type=kwargs.get("memory_type"),
                    status=kwargs.get("status"),
                    include_history=bool(kwargs.get("include_history") or False),
                    min_confidence=kwargs.get("min_confidence"),
                    limit=int(kwargs.get("limit") or 20),
                )
                payload = {"entries": hits, "total": len(hits), "filtered": True}
                return ToolResult(success=True, data=json.dumps(payload, ensure_ascii=False), structured_data={"wiki": payload, "entries": hits, "total": len(hits)})
            try:
                wiki = await self.wiki_service.get_wiki(self.session_id, project_id=self.project_id)
            except WikiNotFoundError:
                wiki = await self.wiki_service.ensure_wiki(self.session_id, self.project_id)
        except WikiError as exc:
            return ToolResult(success=False, data="", error=f"{exc.code}: {exc.message}")
        except Exception as exc:  # noqa: BLE001 - 工具错误回传给 Agent
            return ToolResult(success=False, data="", error=str(exc))
        data = json.dumps(wiki, ensure_ascii=False)
        return ToolResult(success=True, data=data, structured_data={"wiki": wiki})


class WriteRuntimeWikiTool(BaseTool):
    name = "write_runtime_wiki"
    description = (
        "在当前分析会话的 Runtime Wiki 中新增或更新一条工作记忆条目"
        "（section/key 唯一），用于记录发现、决策草案、待验证问题等。"
        "不会自动写入长期知识库；冻结后拒绝写入。"
    )
    required_permissions = ["write:memory"]
    parameters_schema = {
        "name": "write_runtime_wiki",
        "description": description,
        "parameters": {
            "type": "object",
            "properties": {
                "section": {
                    "type": "string",
                    "description": "章节，如 findings / decisions / open_questions",
                },
                "key": {"type": "string", "description": "同章节内唯一键"},
                "content": {"type": "string", "description": "条目内容"},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "标签列表",
                },
                "confidence": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 1,
                    "description": "置信度 0~1",
                },
                "memory_type": {"type": "string", "enum": ["FACT", "DECISION", "FINDING", "ASSUMPTION", "EXPERIENCE"]},
                "status": {"type": "string", "enum": ["ACTIVE", "SUPERSEDED", "CONFLICTED", "ARCHIVED"]},
                "supersedes": {"type": "string"},
                "conflicts_with": {"type": "array", "items": {"type": "string"}},
                "source_refs": {"type": "array"},
                "expires_at": {"type": "string"},
            },
            "required": ["section", "key", "content"],
        },
    }

    def __init__(
        self,
        *,
        session_id: str,
        project_id: str,
        wiki_service: RuntimeWikiService | None = None,
    ) -> None:
        self.session_id = session_id
        self.project_id = project_id
        self.wiki_service = wiki_service

    async def execute(self, **kwargs) -> ToolResult:
        if self.wiki_service is None:
            return ToolResult(success=False, data="", error="Runtime Wiki service not configured")
        section = str(kwargs.get("section") or "").strip()
        key = str(kwargs.get("key") or "").strip()
        content = kwargs.get("content")
        if not section or not key or content is None:
            return ToolResult(success=False, data="", error="section、key、content 均为必填参数")
        tags = kwargs.get("tags")
        confidence = kwargs.get("confidence")
        try:
            wiki = await self.wiki_service.upsert_entry(
                self.session_id,
                self.project_id,
                section=section,
                key=key,
                content=str(content),
                tags=list(tags) if isinstance(tags, list) else None,
                confidence=float(confidence) if confidence is not None else None,
                memory_type=str(kwargs.get("memory_type") or "FACT"),
                status=str(kwargs.get("status") or "ACTIVE"),
                supersedes=kwargs.get("supersedes"),
                conflicts_with=list(kwargs.get("conflicts_with") or []) if isinstance(kwargs.get("conflicts_with"), list) else None,
                source_refs=list(kwargs.get("source_refs") or []) if isinstance(kwargs.get("source_refs"), list) else None,
                expires_at=kwargs.get("expires_at"),
            )
        except WikiError as exc:
            return ToolResult(success=False, data="", error=f"{exc.code}: {exc.message}")
        except Exception as exc:  # noqa: BLE001
            return ToolResult(success=False, data="", error=str(exc))
        entry_id = ""
        entries = wiki.get("entries") if isinstance(wiki, dict) else []
        if isinstance(entries, list):
            for entry in entries:
                if (
                    isinstance(entry, dict)
                    and entry.get("section") == section
                    and entry.get("key") == key
                ):
                    entry_id = str(entry.get("id") or "")
                    break
        payload = {
            "entry_id": entry_id,
            "revision": wiki["revision"],
            "section": section,
            "key": key,
            "frozen": wiki["frozen"],
        }
        return ToolResult(
            success=True,
            data=json.dumps(payload, ensure_ascii=False),
            structured_data={"wiki": wiki, "entry_id": entry_id},
        )


class PromoteWikiEntryTool(BaseTool):
    name = "promote_wiki_entry"
    description = (
        "显式将当前会话 Runtime Wiki 的一条条目提炼为长期知识候选，"
        "提交到 knowledge-service 待审队列（analysis 来源默认待审）。"
        "同一 entry/revision 重复调用幂等。"
    )
    required_permissions = ["write:memory"]
    parameters_schema = {
        "name": "promote_wiki_entry",
        "description": description,
        "parameters": {
            "type": "object",
            "properties": {
                "entry_id": {
                    "type": "string",
                    "description": (
                        "Wiki 条目 ID（优先使用 write_runtime_wiki 返回的 entry_id；"
                        "也兼容 section/key 或当前 Wiki 内唯一的 key）"
                    ),
                },
                "entity_type": {
                    "type": "string",
                    "description": "目标知识节点类型（本体 canonical 名，如 Glossary/Risk/Constraint）",
                },
                "title": {"type": "string", "description": "知识标题"},
                "content": {"type": "string", "description": "知识正文（缺省使用条目内容）"},
                "properties": {
                    "type": "object",
                    "description": "类型特有属性",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "标签（缺省使用条目 tags）",
                },
            },
            "required": ["entry_id", "entity_type", "title"],
        },
    }

    def __init__(
        self,
        *,
        session_id: str,
        project_id: str,
        wiki_service: RuntimeWikiService | None = None,
        knowledge_client: Any | None = None,
        actor_id: str | None = None,
        request_id: str | None = None,
    ) -> None:
        self.session_id = session_id
        self.project_id = project_id
        self.wiki_service = wiki_service
        self.knowledge_client = knowledge_client
        self.actor_id = actor_id or f"system:analysis:{session_id}"
        self.request_id = request_id

    async def _resolve_entry(self, entry_id: str) -> dict[str, Any]:
        """按条目 UUID / section/key / 唯一 key 解析当前会话 Wiki 条目。"""
        try:
            return await self.wiki_service.get_entry(
                entry_id, session_id=self.session_id, project_id=self.project_id
            )
        except (WikiValidationError, WikiNotFoundError):
            pass
        wiki = await self.wiki_service.get_wiki(
            self.session_id, project_id=self.project_id, include_entries=True
        )
        entries = [
            entry
            for entry in (wiki.get("entries") or [])
            if isinstance(entry, dict) and entry.get("status") != "archived"
        ]
        requested = entry_id.strip().strip("/")
        matches: list[dict[str, Any]] = []
        for entry in entries:
            aliases = {str(entry.get("id") or ""), str(entry.get("key") or "")}
            section = str(entry.get("section") or "")
            key = str(entry.get("key") or "")
            if section and key:
                aliases.update({f"{section}/{key}", f"{section}:{key}"})
            if requested in aliases:
                matches.append(entry)
        if len(matches) == 1:
            return matches[0]
        available = ", ".join(
            f"{entry.get('id')}({entry.get('section')}/{entry.get('key')})" for entry in entries[:8]
        )
        suffix = (
            f"；可用条目: {available}"
            if available
            else "；当前 Wiki 尚无条目，请先调用 write_runtime_wiki"
        )
        if len(matches) > 1:
            raise WikiValidationError(f"entry_id 匹配到多个条目，请使用明确 ID{suffix}")
        raise WikiNotFoundError(f"Wiki 条目不存在: {entry_id}{suffix}")

    async def execute(self, **kwargs) -> ToolResult:
        if self.wiki_service is None:
            return ToolResult(success=False, data="", error="Runtime Wiki service not configured")
        if self.knowledge_client is None:
            return ToolResult(
                success=False, data="", error="knowledge-service client not configured"
            )
        entry_id = str(kwargs.get("entry_id") or "").strip()
        entity_type = str(kwargs.get("entity_type") or "").strip()
        title = str(kwargs.get("title") or "").strip()
        if not entry_id or not entity_type or not title:
            return ToolResult(
                success=False,
                data="",
                error="entry_id、entity_type、title 均为必填参数",
            )
        from reqradar.infrastructure.knowledge import (
            KnowledgeServiceError,
            build_service_principal,
        )

        try:
            entry = await self._resolve_entry(entry_id)
            wiki = await self.wiki_service.get_wiki(
                self.session_id, project_id=self.project_id, include_entries=False
            )
            entry = {**entry, "project_id": self.project_id}
            operation_id, items = build_wiki_promotion_item(
                entry=entry,
                session_id=self.session_id,
                wiki_revision=int(wiki.get("revision", 0)),
                entity_type=entity_type,
                title=title,
                content=kwargs.get("content"),
                properties=kwargs.get("properties")
                if isinstance(kwargs.get("properties"), dict)
                else None,
                tags=kwargs.get("tags") if isinstance(kwargs.get("tags"), list) else None,
            )
        except WikiError as exc:
            return ToolResult(success=False, data="", error=f"{exc.code}: {exc.message}")
        except Exception as exc:  # noqa: BLE001
            return ToolResult(success=False, data="", error=str(exc))

        principal = build_service_principal(
            actor_id=self.actor_id,
            project_id=self.project_id,
            caller_service="cognitive-rt",
            request_id=self.request_id,
        )
        try:
            result = await self.knowledge_client.submit(
                principal,
                project_id=self.project_id,
                operation_id=operation_id,
                items=items,
                batch_type="submit_knowledge",
            )
        except KnowledgeServiceError as exc:
            return ToolResult(success=False, data="", error=f"{exc.code}: {exc.message}")
        except Exception as exc:  # noqa: BLE001
            return ToolResult(success=False, data="", error=str(exc))

        payload = {
            "operation_id": operation_id,
            "wiki_revision": int(wiki.get("revision", 0)),
            "result": result,
        }
        return ToolResult(
            success=True,
            data=json.dumps(payload, ensure_ascii=False),
            structured_data=payload,
        )
