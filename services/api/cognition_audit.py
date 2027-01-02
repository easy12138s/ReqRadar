"""项目认知质量审计读模型（复用现有 cognition/knowledge 统计，不重复计数 SQL）。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.kernel.models import (
    CodeDependency,
    CodeModule,
    GitCommit,
    ProjectSource,
    RequirementCodeLink,
)
from services.api import knowledge_proxy


async def _count(session: AsyncSession, stmt: Any) -> int:
    return int((await session.execute(stmt)).scalar_one() or 0)


async def build_cognition_audit(
    session: AsyncSession,
    user: dict[str, Any],
    project_id: str,
    *,
    thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """汇总代码/依赖/关联/知识治理/待审/审计记录并通过门槛检查。"""
    pid = uuid.UUID(project_id)
    thresholds = thresholds or {}
    counts = {
        "sources": await _count(
            session,
            select(func.count())
            .select_from(ProjectSource)
            .where(ProjectSource.project_id == pid, ProjectSource.is_active.is_(True)),
        ),
        "code_modules": await _count(
            session,
            select(func.count())
            .select_from(CodeModule)
            .where(CodeModule.project_id == pid, CodeModule.is_stale.is_(False)),
        ),
        "stale_code_modules": await _count(
            session,
            select(func.count())
            .select_from(CodeModule)
            .where(CodeModule.project_id == pid, CodeModule.is_stale.is_(True)),
        ),
        "code_dependencies": await _count(
            session,
            select(func.count())
            .select_from(CodeDependency)
            .where(CodeDependency.project_id == pid, CodeDependency.is_stale.is_(False)),
        ),
        "requirement_code_links": await _count(
            session,
            select(func.count())
            .select_from(RequirementCodeLink)
            .where(
                RequirementCodeLink.project_id == pid,
                RequirementCodeLink.is_stale.is_(False),
            ),
        ),
        "git_commits": await _count(
            session,
            select(func.count())
            .select_from(GitCommit)
            .where(GitCommit.project_id == pid, GitCommit.is_stale.is_(False)),
        ),
    }
    knowledge_stats: dict[str, Any] = {}
    try:
        knowledge_stats = await knowledge_proxy.project_knowledge_stats(user, project_id)
    except Exception as exc:  # noqa: BLE001 - 审计降级不阻断
        knowledge_stats = {"error": type(exc).__name__}

    knowledge_available = isinstance(knowledge_stats, dict) and "error" not in knowledge_stats
    by_trust = knowledge_stats.get("by_trust") if isinstance(knowledge_stats, dict) else {}
    by_trust = by_trust if isinstance(by_trust, dict) else {}
    by_freshness = (
        knowledge_stats.get("by_freshness") if isinstance(knowledge_stats, dict) else {}
    )
    by_freshness = by_freshness if isinstance(by_freshness, dict) else {}
    by_type = knowledge_stats.get("by_type") if isinstance(knowledge_stats, dict) else {}
    by_type = by_type if isinstance(by_type, dict) else {}
    total_nodes = int(
        (knowledge_stats.get("approved") or knowledge_stats.get("total") or 0)
        if isinstance(knowledge_stats, dict)
        else 0
    )
    needs_review = int(by_trust.get("needs_review", 0) or 0)
    sourced_verified = int(by_trust.get("verified", 0) or 0) + int(
        by_trust.get("sourced", 0) or 0
    )
    evidence_ratio = round(sourced_verified / total_nodes, 4) if total_nodes else 0.0

    min_dependencies = int(thresholds.get("min_code_dependencies", 1))
    min_links = int(thresholds.get("min_requirement_code_links", 0))
    min_evidence_ratio = float(thresholds.get("min_sourced_or_verified_ratio", 0.0))
    checks: list[dict[str, Any]] = [
        {
            "key": "knowledge_stats_available",
            "label": "知识服务统计可用",
            "status": "pass" if knowledge_available else "fail",
            "detail": "知识服务正常"
            if knowledge_available
            else f"知识服务不可用: {knowledge_stats.get('error') if isinstance(knowledge_stats, dict) else 'unknown'}",
        },
        {
            "key": "sources_configured",
            "label": "已配置启用的代码数据源",
            "status": "pass" if counts["sources"] > 0 else "warn",
            "detail": f"{counts['sources']} 个数据源",
        },
        {
            "key": "code_indexed",
            "label": "代码索引完成",
            "status": "pass" if counts["code_modules"] > 0 else "fail",
            "detail": f"{counts['code_modules']} 个有效代码模块",
        },
        {
            "key": "code_dependencies",
            "label": "代码依赖已生成",
            "status": "pass" if counts["code_dependencies"] >= min_dependencies else "warn",
            "detail": f"{counts['code_dependencies']} 条有效依赖",
        },
        {
            "key": "requirement_code_links",
            "label": "需求—代码关联已生成",
            "status": (
                "pass"
                if counts["requirement_code_links"] > 0
                and counts["requirement_code_links"] >= min_links
                else "warn"
            ),
            "detail": (
                f"{counts['requirement_code_links']} 条有效关联"
                if counts["requirement_code_links"] > 0
                else "尚未生成需求与代码关联（0 条）"
            ),
        },
        {
            "key": "knowledge_governance_evidence",
            "label": "知识治理证据覆盖",
            "status": "pass"
            if total_nodes == 0 or evidence_ratio >= min_evidence_ratio
            else "warn",
            "detail": f"{sourced_verified}/{total_nodes} 条为 verified/sourced",
        },
        {
            "key": "knowledge_freshness",
            "label": "失效/冲突知识检查",
            "status": "warn"
            if int(by_freshness.get("stale", 0) or 0)
            + int(by_freshness.get("conflicted", 0) or 0)
            > 0
            else "pass",
            "detail": (
                f"stale={int(by_freshness.get('stale', 0) or 0)} "
                f"conflicted={int(by_freshness.get('conflicted', 0) or 0)}"
            ),
        },
    ]
    failed = [c["key"] for c in checks if c["status"] == "fail"]
    warnings = [c["key"] for c in checks if c["status"] == "warn"]
    return {
        "project_id": project_id,
        "generated_at": datetime.now(UTC).isoformat(),
        "ready": not failed and not warnings,
        "failed_checks": failed,
        "warning_checks": warnings,
        "checks": checks,
        "code": counts,
        "knowledge": {
            "total": total_nodes,
            "by_type": by_type,
            "by_freshness": by_freshness,
            "by_trust": by_trust,
            "needs_review": needs_review,
            "sourced_or_verified_ratio": evidence_ratio,
            "pending_reviews": int(
                knowledge_stats.get("pending_reviews", 0)
                if isinstance(knowledge_stats, dict)
                else 0
            ),
        },
        "thresholds": {
            "min_code_dependencies": min_dependencies,
            "min_requirement_code_links": min_links,
            "min_sourced_or_verified_ratio": min_evidence_ratio,
        },
    }
