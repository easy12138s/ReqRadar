"""embedding 模型/提供商一致性检测：签名构造与变更决策（纯函数，可单测）。

签名 "provider:model" 用于在应用启动时比对「本次启动的 embedding 模型」与
「上次启动记录的模型」，检测是否发生了 provider/model 切换，从而提示 admin
存量向量由旧模型生成、需重嵌或回退。详见 knowledge/models.EmbeddingState。
"""

from __future__ import annotations

from typing import Any

# 当前进程实际使用的 embedding 签名（由 lifespan 在健康检查后注入）。
# 向量写入与检索统一按 (profile_id, model_signature) 过滤，旧向量不会被静默混用。
_ACTIVE_EMBEDDING_SIGNATURE: str | None = None


def set_active_embedding_signature(signature: str | None) -> None:
    global _ACTIVE_EMBEDDING_SIGNATURE
    _ACTIVE_EMBEDDING_SIGNATURE = signature or None


def build_configured_signature(settings: Any) -> str:
    """无 embedding /health 时的确定性兜底签名（测试/离线环境用，读写两侧一致）。"""
    profile = str(getattr(settings, "EMBEDDING_PROFILE", "knowledge_default") or "")
    dimension = getattr(settings, "EMBEDDING_DIMENSION", 1024)
    version = str(getattr(settings, "EMBEDDING_PROFILE_VERSION", "") or "")
    signature = f"{profile}:local::{dimension}"
    if version:
        signature += f"@{version}"
    return signature


def get_active_embedding_signature(settings: Any | None = None) -> str:
    if _ACTIVE_EMBEDDING_SIGNATURE:
        return _ACTIVE_EMBEDDING_SIGNATURE
    if settings is None:
        from reqradar.knowledge_svc.config import get_settings

        settings = get_settings()
    return build_configured_signature(settings)


def resolve_profile_signature(settings: Any, health: dict[str, Any]) -> str:
    """统一启动健康检查与同步记录使用的签名口径。"""
    profile = str(getattr(settings, "EMBEDDING_PROFILE", "") or "")
    version = str(getattr(settings, "EMBEDDING_PROFILE_VERSION", "") or health.get("version") or "")
    return compute_profile_signature(profile, health, version)


def compute_signature(health: dict) -> str:
    """从 embedding 服务 /health 响应构造签名。

    health 形如 {"provider": "local", "model": "/models/Qwen3-Embedding-0.6B", ...}。
    缺 provider 时退回 "local"（兼容旧版 health 无该字段）；缺 model 返回空串作为占位。
    """
    provider = health.get("provider") or "local"
    model = health.get("model") or ""
    return f"{provider}:{model}"


def compute_profile_signature(profile_id: str, health: dict, profile_version: str = "") -> str:
    """按 Profile 契约构造签名：profile:provider:model:dimension[@version]。"""
    provider = health.get("provider") or "local"
    model = health.get("model") or ""
    dimension = health.get("dimension", "")
    signature = f"{profile_id}:{provider}:{model}:{dimension}"
    if profile_version:
        signature += f"@{profile_version}"
    return signature


def decide_embedding_change(
    latest_signature: str | None, current_signature: str
) -> tuple[str, bool]:
    """据最近一条历史签名与当前签名决定动作。

    返回 (action, changed)：
    - ("baseline", False)：无历史（首次启动），应写基线，不告警。
    - ("unchanged", False)：签名一致，不写、不告警。
    - ("changed", True)：签名不一致（发生切换），应写新记录并告警。
    """
    if latest_signature is None:
        return ("baseline", False)
    if latest_signature == current_signature:
        return ("unchanged", False)
    return ("changed", True)


async def sync_embedding_state(
    session_factory,
    settings,
    *,
    health_data: dict | None = None,
) -> dict:
    """比对/记录 embedding_state（baseline/unchanged/changed），返回动作与签名。

    签名 = profile:provider:model:dimension[@version]；首次无基线写一行，签名变化再写一行
    并标记 changed（供日志告警/重嵌提示），不变不写。
    """
    import logging

    from sqlalchemy import select, update

    from reqradar.knowledge_svc.knowledge.models import EmbeddingState, NodeEmbedding

    logger = logging.getLogger("reqradar.knowledge_svc.embedding.consistency")
    if health_data is None:
        return {"action": "skipped", "changed": False, "signature": None}
    expected_profile = settings.EMBEDDING_PROFILE
    if health_data.get("profile") != expected_profile:
        return {
            "action": "skipped",
            "changed": False,
            "signature": None,
            "reason": "profile_mismatch",
        }
    version = str(settings.EMBEDDING_PROFILE_VERSION or health_data.get("version") or "") or None
    current_signature = compute_profile_signature(expected_profile, health_data, version or "")
    async with session_factory() as session:
        latest = (
            await session.execute(
                select(EmbeddingState).order_by(EmbeddingState.detected_at.desc()).limit(1)
            )
        ).scalar_one_or_none()
        action, changed = decide_embedding_change(
            latest.signature if latest is not None else None, current_signature
        )
        if action in {"baseline", "changed"}:
            session.add(
                EmbeddingState(
                    signature=current_signature,
                    profile_id=expected_profile,
                    model=health_data.get("model"),
                    dimension=(
                        int(health_data["dimension"])
                        if health_data.get("dimension") is not None
                        else None
                    ),
                    version=version,
                )
            )
        # 仅在未发生模型切换时，把历史遗留 NULL 签名（升级前存量）回填为当前签名；
        # 发生切换时保留 NULL/旧签名使其被向量检索自动排除，等待显式 reindex。
        if action in {"baseline", "unchanged"}:
            await session.execute(
                update(NodeEmbedding)
                .where(
                    NodeEmbedding.model_signature.is_(None),
                    NodeEmbedding.profile_id == expected_profile,
                )
                .values(model_signature=current_signature)
            )
        await session.commit()
        if changed:
            logger.warning(
                "embedding signature changed: %s -> %s（旧向量已按签名隔离，需执行 reindex）",
                latest.signature if latest is not None else None,
                current_signature,
            )
    return {
        "action": action,
        "changed": changed,
        "signature": current_signature,
    }
