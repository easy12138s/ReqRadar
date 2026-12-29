"""需求—代码多信号关联生成（Requirement knowledge node → CodeModule）。"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.kernel.generic_tokens import GENERIC_LINK_TOKENS

LINK_RULE_VERSION = "links-v1"

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{4,}")
_GENERIC_TOKENS = GENERIC_LINK_TOKENS


def _module_tokens(module: dict[str, Any]) -> set[str]:
    tokens: set[str] = set()
    for key in ("short_name", "qualified_name"):
        raw = str(module.get(key) or "")
        for part in re.split(r"[.:/\\\s-]+", raw):
            token = part.strip().lower()
            if len(token) >= 4 and token not in _GENERIC_TOKENS:
                tokens.add(token)
    file_path = str(module.get("file_path") or "")
    stem = file_path.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
    if len(stem) >= 4 and stem not in _GENERIC_TOKENS:
        tokens.add(stem)
    return tokens


def _path_matches(file_path: str, prefix: str) -> bool:
    fp = str(file_path or "").strip().strip("/")
    p = str(prefix or "").strip().strip("/")
    if not fp or not p:
        return False
    return fp == p or fp.startswith(p + "/") or fp.endswith("/" + p) or f"/{p}/" in fp


def build_requirement_links(
    requirements: list[dict[str, Any]],
    modules: list[dict[str, Any]],
    module_profiles: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """根据需求节点、代码模块与模块画像生成候选关联（带证据与置信度）。"""
    profiles = module_profiles or []
    candidate_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}

    def add(
        requirement: dict[str, Any],
        module: dict[str, Any],
        *,
        link_type: str,
        confidence: float,
        evidence: str,
        evidence_json: dict[str, Any],
    ) -> None:
        req_id = str(requirement.get("node_id") or requirement.get("id") or "")
        module_id = str(module.get("id") or module.get("code_module_id") or "")
        if not req_id or not module_id:
            return
        key = (req_id, module_id, link_type)
        existing = candidate_by_key.get(key)
        if existing is None or confidence > existing["confidence"]:
            candidate_by_key[key] = {
                "requirement_node_id": req_id,
                "requirement_key": requirement.get("requirement_key"),
                "code_module_id": module_id,
                "link_type": link_type,
                "confidence": round(confidence, 4),
                "evidence": evidence,
                "evidence_json": evidence_json,
                "rule_version": LINK_RULE_VERSION,
                "candidate": True,
                "source_kind": "rule_candidate",
            }

    req_by_key: dict[str, dict[str, Any]] = {}
    for req in requirements:
        for ident in (
            req.get("requirement_key"),
            (req.get("properties") or {}).get("external_id"),
            (req.get("source") or {}).get("document_id"),
        ):
            if ident:
                req_by_key[str(ident)] = req

    # 1) ModuleProfile related_requirements + paths/code_refs（高置信结构信号）
    for profile in profiles:
        props = profile.get("properties") or {}
        source = profile.get("source") or {}
        related = [str(x) for x in (props.get("related_requirements") or []) if str(x)]
        raw_paths: list[str] = [str(x) for x in (props.get("paths") or []) if str(x)]
        candidate_refs: list[Any] = []
        if isinstance(source.get("code_refs"), list):
            candidate_refs.extend(source["code_refs"])
        if isinstance(source.get("code_ref"), dict):
            candidate_refs.append(source["code_ref"])
        used_code_refs = any(
            isinstance(ref, dict) and str(ref.get("file_path") or "").strip()
            for ref in candidate_refs
        )
        for ref in candidate_refs:
            if isinstance(ref, dict) and ref.get("file_path"):
                raw_paths.append(str(ref["file_path"]))
        paths: list[str] = []
        for path in raw_paths:
            cleaned = path.strip()
            if cleaned and cleaned not in paths:
                paths.append(cleaned)
        if not related or not paths:
            continue
        for rel in related:
            req = req_by_key.get(rel)
            if req is None:
                continue
            for module in modules:
                fp = str(module.get("file_path") or "")
                if not any(_path_matches(fp, path) for path in paths):
                    continue
                add(
                    req,
                    module,
                    link_type="rule_match",
                    confidence=0.9,
                    evidence=(
                        f"ModuleProfile「{props.get('module_name') or profile.get('title') or ''}」"
                        f" related_requirements 命中 {rel}，路径匹配 {fp}"
                    ),
                    evidence_json={
                        "signal": "module_profile_related_requirements",
                        "module_profile_id": str(
                            profile.get("node_id") or profile.get("id") or ""
                        ),
                        "module_name": props.get("module_name"),
                        "paths": paths,
                        "paths_source": "code_refs" if used_code_refs else "properties.paths",
                        "file_path": fp,
                        "matched_requirement_key": rel,
                    },
                )

    # 2) 需求文本代码标识符匹配（中置信）
    module_tokens: dict[str, list[dict[str, Any]]] = {}
    for module in modules:
        for token in _module_tokens(module):
            module_tokens.setdefault(token, []).append(module)

    for req in requirements:
        props = req.get("properties") or {}
        text = "\n".join(
            [
                str(req.get("title") or ""),
                str(req.get("content") or ""),
                str(props.get("acceptance_criteria") or ""),
            ]
        )
        tokens = {m.group(0).lower() for m in _IDENT_RE.finditer(text)}
        tokens = {t for t in tokens if t not in _GENERIC_TOKENS}
        matched: list[tuple[dict[str, Any], str]] = []
        for token in sorted(tokens):
            for module in module_tokens.get(token, []):
                matched.append((module, token))
        # 每个需求最多输出 20 条词面候选，避免噪音膨胀
        seen_modules: set[str] = set()
        for module, token in matched[:20]:
            mid = str(module.get("id") or module.get("code_module_id") or "")
            if mid in seen_modules:
                continue
            seen_modules.add(mid)
            fp = str(module.get("file_path") or "")
            add(
                req,
                module,
                link_type="annotation",
                confidence=0.7,
                evidence=f"需求文本标识符 {token} 命中代码模块 {module.get('short_name')} ({fp})",
                evidence_json={
                    "signal": "identifier_match",
                    "token": token,
                    "file_path": fp,
                    "symbol": module.get("qualified_name") or module.get("short_name"),
                    "line_start": module.get("line_start"),
                },
            )

    return list(candidate_by_key.values())


async def sync_requirement_code_links(
    session: AsyncSession,
    project_id: uuid.UUID,
    *,
    requirement_links: list[dict[str, Any]],
) -> dict[str, Any]:
    """幂等写入新模型需求—代码关联，并标记失效链接 stale（不触碰 chunk 旧链路）。"""
    from reqradar.kernel.models import RequirementCodeLink

    existing_links = list(
        (
            await session.execute(
                select(RequirementCodeLink).where(
                    RequirementCodeLink.project_id == project_id,
                    (
                        RequirementCodeLink.requirement_node_id.is_not(None)
                        | RequirementCodeLink.requirement_key.is_not(None)
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    existing_by_key = {
        (
            str(link.requirement_node_id or ""),
            str(link.code_module_id or ""),
            link.link_type,
        ): link
        for link in existing_links
    }
    now = datetime.now(UTC)
    generated: set[tuple[str, str, str]] = set()
    created = 0
    updated = 0
    for row in requirement_links:
        req_id = str(row["requirement_node_id"])
        module_id = str(row["code_module_id"])
        link_type = str(row["link_type"])
        key = (req_id, module_id, link_type)
        generated.add(key)
        link = existing_by_key.get(key)
        if link is None:
            link = RequirementCodeLink(
                id=uuid.uuid4(),
                project_id=project_id,
                requirement_node_id=uuid.UUID(req_id),
                requirement_key=row.get("requirement_key"),
                code_module_id=uuid.UUID(module_id),
                link_type=link_type,
            )
            session.add(link)
            created += 1
        else:
            updated += 1
        link.requirement_key = row.get("requirement_key") or link.requirement_key
        link.confidence = float(row.get("confidence") or 0.5)
        link.evidence = str(row.get("evidence") or "")
        link.evidence_json = dict(row.get("evidence_json") or {})
        link.rule_version = str(row.get("rule_version") or LINK_RULE_VERSION)
        link.is_stale = False
        link.updated_at = now

    stale = 0
    for link in existing_links:
        key = (
            str(link.requirement_node_id or ""),
            str(link.code_module_id or ""),
            link.link_type,
        )
        if key in generated:
            continue
        if not link.is_stale:
            link.is_stale = True
            link.updated_at = now
            stale += 1
    return {"created": created, "updated": updated, "stale": stale, "generated": len(generated)}


DERIVED_LINK_TYPE = "rule_match"
DERIVED_LINK_VERSION = "derive-asset-binding-v1"


def _is_derived_link(link: Any) -> bool:
    evidence_json = link.evidence_json if isinstance(link.evidence_json, dict) else {}
    return (
        str(link.rule_version or "") == DERIVED_LINK_VERSION
        or str(evidence_json.get("source_kind") or "") == "derived"
    )


async def derive_requirement_code_links(
    session: AsyncSession,
    project_id: uuid.UUID,
    *,
    relations: list[dict[str, Any]],
) -> dict[str, Any]:
    """由已确认需求—资产关系与资产 code_ref 幂等派生代码模块关联。

    规则生成的旧链接不删除也不触碰；只维护 link_type=asset_binding 的派生行，
    不再成立的行标 stale 保留历史。
    """
    from reqradar.ingestion.code_asset_binding import (
        normalize_code_ref,
        resolve_module_for_ref_async,
    )
    from reqradar.kernel.models import RequirementCodeLink

    generated_links: dict[tuple[uuid.UUID, uuid.UUID, str], dict[str, Any]] = {}
    for relation in relations:
        req_raw = relation.get("requirement_node_id")
        try:
            req_id = uuid.UUID(str(req_raw))
        except (ValueError, TypeError, AttributeError):
            continue
        raw_ref = relation.get("code_ref")
        try:
            ref = normalize_code_ref(raw_ref)
        except ValueError:
            continue
        if not ref:
            continue
        module = await resolve_module_for_ref_async(session, project_id, ref)
        if module is None:
            continue
        key = (req_id, module.id, DERIVED_LINK_TYPE)
        if key in generated_links:
            continue
        asset_node_id = str(relation.get("asset_node_id") or "")
        file_path = module.file_path
        generated_links[key] = {
            "requirement_node_id": req_id,
            "requirement_key": relation.get("requirement_key"),
            "code_module_id": module.id,
            "link_type": DERIVED_LINK_TYPE,
            "confidence": 0.95,
            "evidence": (
                f"已确认需求关联研发资产 {asset_node_id or 'unknown'}，"
                f"资产绑定代码 {file_path}:{module.line_start}-{module.line_end or module.line_start}"
            ),
            "evidence_json": {
                "signal": "confirmed_requirement_asset",
                "source_kind": "derived",
                "asset_node_id": asset_node_id or None,
                "code_ref": ref,
                "requirement_key": relation.get("requirement_key"),
            },
            "rule_version": DERIVED_LINK_VERSION,
        }

    existing = [
        link
        for link in (
            (
                await session.execute(
                    select(RequirementCodeLink).where(
                        RequirementCodeLink.project_id == project_id,
                        RequirementCodeLink.link_type == DERIVED_LINK_TYPE,
                    )
                )
            )
            .scalars()
            .all()
        )
        if _is_derived_link(link)
    ]
    existing_by_key = {
        (
            link.requirement_node_id
            if isinstance(link.requirement_node_id, uuid.UUID)
            else uuid.UUID(str(link.requirement_node_id)),
            link.code_module_id,
            link.link_type,
        ): link
        for link in existing
        if link.requirement_node_id is not None and link.code_module_id is not None
    }
    now = datetime.now(UTC)
    created = 0
    updated = 0
    for key, row in generated_links.items():
        link = existing_by_key.get(key)
        if link is None:
            link = RequirementCodeLink(
                id=uuid.uuid4(),
                project_id=project_id,
                requirement_node_id=row["requirement_node_id"],
                code_module_id=row["code_module_id"],
                link_type=row["link_type"],
            )
            session.add(link)
            created += 1
        else:
            updated += 1
        link.requirement_key = row.get("requirement_key") or link.requirement_key
        link.confidence = float(row["confidence"])
        link.evidence = str(row["evidence"])
        link.evidence_json = dict(row["evidence_json"])
        link.rule_version = row["rule_version"]
        link.is_stale = False
        link.updated_at = now

    stale = 0
    for key, link in existing_by_key.items():
        if key in generated_links:
            continue
        if not link.is_stale:
            link.is_stale = True
            link.updated_at = now
            stale += 1
    module_count = 0
    if generated_links:
        module_count = len({key[1] for key in generated_links})
    return {
        "generated": len(generated_links),
        "created": created,
        "updated": updated,
        "stale": stale,
        "modules": module_count,
    }
