""".env 幂等初始化默认 Provider/Model/Profile/Agent 记录。"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from reqradar.kernel.models import (
    Agent,
    AgentProfile,
    ConfigVersion,
    LLMModel,
    LLMProvider,
)
from reqradar.llm.crypto import MasterKeyError, encrypt_secret
from reqradar.llm.tool_manifest import list_tool_names

logger = logging.getLogger("reqradar.llm.env_seed")

DEFAULT_PROVIDER_KEY = "default"
DEFAULT_MODEL_KEY = "default-chat"
DEFAULT_PROFILE_KEY = "default"
DEFAULT_AGENT_KEY = "default"

DEFAULT_ALLOWED_OVERRIDE_FIELDS = [
    "temperature",
    "top_p",
    "max_output_tokens",
    "thinking",
    "stop",
    "tools",
    "tools_mode",
    "response_format",
]


def _env_value(env: dict[str, Any], key: str, default: str = "") -> str:
    value = env.get(key)
    if value is None:
        value = os.environ.get(key, default)
    return str(value or "").strip()


def _build_seed_values(env: dict[str, Any]) -> dict[str, Any]:
    base_url = _env_value(env, "LLM_BASE_URL", "https://api.openai.com/v1")
    model_id = _env_value(env, "LLM_MODEL", "gpt-4o-mini")
    api_key = _env_value(env, "LLM_API_KEY")
    reasoning_effort = _env_value(env, "LLM_REASONING_EFFORT")
    try:
        max_tokens = int(float(_env_value(env, "LLM_MAX_TOKENS", "8192") or 8192))
    except ValueError:
        max_tokens = 8192
    try:
        temperature = float(_env_value(env, "LLM_TEMPERATURE", "0.7") or 0.7)
    except ValueError:
        temperature = 0.7
    capabilities = {
        "input_modalities": ["text"],
        "output_modalities": ["text"],
        "structured_output_kind": "prompt_json",
        "supports_tool_calling": True,
        "thinking_kind": "reasoning_effort" if reasoning_effort else "none",
        "requires_reasoning_content_passthrough": True,
        "max_tokens_includes_reasoning": True,
        "cache_kind": "none",
        "context_window": 128000,
        "max_output_tokens": max_tokens,
        "degrade_params": [],
        "provider_extensions": {},
    }
    credentials_envelope = None
    if api_key:
        raw_master = env.get("LLM_CREDENTIAL_MASTER_KEY")
        if raw_master is None:
            raw_master = os.environ.get("LLM_CREDENTIAL_MASTER_KEY")
        try:
            credentials_envelope = encrypt_secret(
                json.dumps({"api_key": api_key}, ensure_ascii=False), raw_master
            )
        except MasterKeyError as exc:
            logger.warning("未配置有效主密钥，跳过默认 Provider 凭据初始化: %s", exc)
    return {
        "base_url": base_url,
        "model_id": model_id,
        "api_key": api_key,
        "api_key_last4": api_key[-4:] if (api_key and credentials_envelope) else None,
        "credentials_encrypted": credentials_envelope,
        "capabilities": capabilities,
        "default_params": {"temperature": temperature, "max_output_tokens": max_tokens},
    }


def _snapshot_profile(profile: AgentProfile) -> dict[str, Any]:
    return {
        "id": str(profile.id),
        "key": profile.key,
        "name": profile.name,
        "description": profile.description,
        "primary_model_id": str(profile.primary_model_id) if profile.primary_model_id else None,
        "fallback_model_id": str(profile.fallback_model_id) if profile.fallback_model_id else None,
        "params": dict(profile.params or {}),
        "budget": dict(profile.budget or {}),
        "timeout_ms": profile.timeout_ms,
        "retry_policy": dict(profile.retry_policy or {}),
        "version": profile.version,
        "enabled": profile.enabled,
    }


def _snapshot_agent(agent: Agent) -> dict[str, Any]:
    return {
        "id": str(agent.id),
        "key": agent.key,
        "name": agent.name,
        "role": agent.role,
        "system_prompt": agent.system_prompt,
        "profile_id": str(agent.profile_id) if agent.profile_id else None,
        "context_config": dict(agent.context_config or {}),
        "tools": list(agent.tools or []),
        "tools_mode": agent.tools_mode,
        "run_params": dict(agent.run_params or {}),
        "output_constraints": dict(agent.output_constraints or {}),
        "allowed_override_fields": list(agent.allowed_override_fields or []),
        "version": agent.version,
        "enabled": agent.enabled,
    }


def _create_config_version(
    session_like: AsyncSession | Session,
    *,
    target_type: str,
    target_id: Any,
    target_key: str,
    version: int,
    snapshot: dict[str, Any],
    created_by: str = "env_seed",
) -> ConfigVersion:
    row = ConfigVersion(
        target_type=target_type,
        target_id=target_id,
        target_key=target_key,
        version=version,
        full_snapshot_json=snapshot,
        diff_json={},
        change_summary="env seed",
        created_by=created_by,
    )
    session_like.add(row)
    return row


async def seed_default_llm_config_async(
    session_factory: Any, *, env: dict[str, Any] | None = None
) -> dict[str, Any]:
    """异步幂等初始化默认记录；已存在稳定 key 的记录不会被覆盖。"""
    if session_factory is None:
        return {"seeded": False, "reason": "no_session_factory"}
    seed_env = dict(env) if env is not None else dict(os.environ)
    values = _build_seed_values(seed_env)
    created: list[str] = []
    async with session_factory() as session:
        provider = (
            await session.execute(select(LLMProvider).where(LLMProvider.key == DEFAULT_PROVIDER_KEY))
        ).scalar_one_or_none()
        if provider is None:
            provider = LLMProvider(
                key=DEFAULT_PROVIDER_KEY,
                name="Default Provider",
                protocol="openai_compatible",
                base_url=values["base_url"],
                credentials_encrypted=values["credentials_encrypted"],
                api_key_last4=values["api_key_last4"],
                delete_state="active",
                enabled=True,
                created_by="env_seed",
            )
            session.add(provider)
            await session.flush()
            created.append("llm_provider")
        model = (
            await session.execute(select(LLMModel).where(LLMModel.key == DEFAULT_MODEL_KEY))
        ).scalar_one_or_none()
        if model is None:
            model = LLMModel(
                key=DEFAULT_MODEL_KEY,
                provider_id=provider.id,
                name=values["model_id"] or "Default Chat",
                model_id=values["model_id"],
                capabilities=values["capabilities"],
                default_params=values["default_params"],
                delete_state="active",
                enabled=True,
                created_by="env_seed",
            )
            session.add(model)
            await session.flush()
            created.append("llm_model")
        profile = (
            await session.execute(select(AgentProfile).where(AgentProfile.key == DEFAULT_PROFILE_KEY))
        ).scalar_one_or_none()
        if profile is None:
            profile = AgentProfile(
                key=DEFAULT_PROFILE_KEY,
                name="Default Profile",
                description="由 .env 初始化的默认 Profile",
                primary_model_id=model.id,
                params={},
                budget={},
                timeout_ms=120000,
                retry_policy={"max_retries": 2, "backoff_base_ms": 500, "backoff_max_ms": 8000},
                version=1,
                enabled=True,
                created_by="env_seed",
            )
            session.add(profile)
            await session.flush()
            created.append("agent_profile")
            _create_config_version(
                session,
                target_type="agent_profile",
                target_id=profile.id,
                target_key=profile.key,
                version=1,
                snapshot=_snapshot_profile(profile),
            )
        agent = (await session.execute(select(Agent).where(Agent.key == DEFAULT_AGENT_KEY))).scalar_one_or_none()
        if agent is None:
            agent = Agent(
                key=DEFAULT_AGENT_KEY,
                name="Default Analysis Agent",
                role="requirement_analysis",
                system_prompt="",
                profile_id=profile.id,
                context_config={},
                tools=list_tool_names(),
                tools_mode="intersect",
                run_params={},
                output_constraints={},
                allowed_override_fields=list(DEFAULT_ALLOWED_OVERRIDE_FIELDS),
                version=1,
                enabled=True,
                created_by="env_seed",
            )
            session.add(agent)
            await session.flush()
            created.append("agent")
            _create_config_version(
                session,
                target_type="agent",
                target_id=agent.id,
                target_key=agent.key,
                version=1,
                snapshot=_snapshot_agent(agent),
            )
        await session.commit()
        return {
            "seeded": bool(created),
            "created": created,
            "provider_id": str(provider.id),
            "model_id": str(model.id),
            "profile_id": str(profile.id),
            "agent_id": str(agent.id),
        }


def seed_default_llm_config_sync(
    sync_session_factory: Any, *, env: dict[str, Any] | None = None
) -> dict[str, Any]:
    """同步版本（output-service 使用同步 SQLAlchemy 会话）。"""
    if sync_session_factory is None:
        return {"seeded": False, "reason": "no_session_factory"}
    seed_env = dict(env) if env is not None else dict(os.environ)
    values = _build_seed_values(seed_env)
    created: list[str] = []
    session = sync_session_factory()
    try:
        provider = session.execute(
            select(LLMProvider).where(LLMProvider.key == DEFAULT_PROVIDER_KEY)
        ).scalar_one_or_none()
        if provider is None:
            provider = LLMProvider(
                key=DEFAULT_PROVIDER_KEY,
                name="Default Provider",
                protocol="openai_compatible",
                base_url=values["base_url"],
                credentials_encrypted=values["credentials_encrypted"],
                api_key_last4=values["api_key_last4"],
                delete_state="active",
                enabled=True,
                created_by="env_seed",
            )
            session.add(provider)
            session.flush()
            created.append("llm_provider")
        model = session.execute(
            select(LLMModel).where(LLMModel.key == DEFAULT_MODEL_KEY)
        ).scalar_one_or_none()
        if model is None:
            model = LLMModel(
                key=DEFAULT_MODEL_KEY,
                provider_id=provider.id,
                name=values["model_id"] or "Default Chat",
                model_id=values["model_id"],
                capabilities=values["capabilities"],
                default_params=values["default_params"],
                delete_state="active",
                enabled=True,
                created_by="env_seed",
            )
            session.add(model)
            session.flush()
            created.append("llm_model")
        profile = session.execute(
            select(AgentProfile).where(AgentProfile.key == DEFAULT_PROFILE_KEY)
        ).scalar_one_or_none()
        if profile is None:
            profile = AgentProfile(
                key=DEFAULT_PROFILE_KEY,
                name="Default Profile",
                description="由 .env 初始化的默认 Profile",
                primary_model_id=model.id,
                params={},
                budget={},
                timeout_ms=120000,
                retry_policy={"max_retries": 2, "backoff_base_ms": 500, "backoff_max_ms": 8000},
                version=1,
                enabled=True,
                created_by="env_seed",
            )
            session.add(profile)
            session.flush()
            created.append("agent_profile")
            _create_config_version(
                session,
                target_type="agent_profile",
                target_id=profile.id,
                target_key=profile.key,
                version=1,
                snapshot=_snapshot_profile(profile),
            )
        agent = session.execute(
            select(Agent).where(Agent.key == DEFAULT_AGENT_KEY)
        ).scalar_one_or_none()
        if agent is None:
            agent = Agent(
                key=DEFAULT_AGENT_KEY,
                name="Default Analysis Agent",
                role="requirement_analysis",
                system_prompt="",
                profile_id=profile.id,
                context_config={},
                tools=list_tool_names(),
                tools_mode="intersect",
                run_params={},
                output_constraints={},
                allowed_override_fields=list(DEFAULT_ALLOWED_OVERRIDE_FIELDS),
                version=1,
                enabled=True,
                created_by="env_seed",
            )
            session.add(agent)
            session.flush()
            created.append("agent")
            _create_config_version(
                session,
                target_type="agent",
                target_id=agent.id,
                target_key=agent.key,
                version=1,
                snapshot=_snapshot_agent(agent),
            )
        session.commit()
        return {
            "seeded": bool(created),
            "created": created,
            "provider_id": str(provider.id),
            "model_id": str(model.id),
            "profile_id": str(profile.id),
            "agent_id": str(agent.id),
        }
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        logger.warning("默认 LLM 配置密封初始化失败: %s", exc)
        return {"seeded": False, "error": str(exc)}
    finally:
        session.close()
