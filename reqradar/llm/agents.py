"""Agent / Profile / ConfigVersion 仓储与服务（版本快照、回滚、软删除）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.kernel.models import (
    Agent,
    AgentProfile,
    ConfigVersion,
    LLMModel,
    OperationAuditLog,
)
from reqradar.llm.resolver import (
    InvalidOverrideError,
    validate_agent_payload,
    validate_profile_payload,
)
from reqradar.llm.tool_manifest import validate_tool_whitelist


class AgentKeyConflictError(ValueError):
    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__(f"Agent key 已存在: {key}")


class AgentKeyImmutableError(ValueError):
    pass


class ProfileKeyConflictError(ValueError):
    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__(f"Profile key 已存在: {key}")


class ProfileKeyImmutableError(ValueError):
    pass


class ModelReferenceError(ValueError):
    pass


class ProfileInUseError(ValueError):
    pass


class VersionNotFoundError(ValueError):
    pass


class AgentNotFoundError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(UTC)


def _uuid_or_none(value: Any) -> UUID | None:
    if value in (None, ""):
        return None
    if isinstance(value, UUID):
        return value
    return UUID(str(value))


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def profile_snapshot(row: AgentProfile) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "key": row.key,
        "name": row.name,
        "description": row.description,
        "primary_model_id": str(row.primary_model_id) if row.primary_model_id else None,
        "fallback_model_id": str(row.fallback_model_id) if row.fallback_model_id else None,
        "params": dict(row.params or {}),
        "budget": dict(row.budget or {}),
        "timeout_ms": row.timeout_ms,
        "retry_policy": dict(row.retry_policy or {}),
        "version": row.version,
        "enabled": row.enabled,
        "deleted_at": _iso(row.deleted_at),
    }


def agent_snapshot(row: Agent) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "key": row.key,
        "name": row.name,
        "role": row.role,
        "model_role": row.model_role,
        "system_prompt": row.system_prompt,
        "profile_id": str(row.profile_id) if row.profile_id else None,
        "context_config": dict(row.context_config or {}),
        "tools": list(row.tools or []),
        "tools_mode": row.tools_mode,
        "run_params": dict(row.run_params or {}),
        "output_constraints": dict(row.output_constraints or {}),
        "allowed_override_fields": list(row.allowed_override_fields or []),
        "version": row.version,
        "enabled": row.enabled,
        "deleted_at": _iso(row.deleted_at),
    }


def profile_to_dict(row: AgentProfile) -> dict[str, Any]:
    data = profile_snapshot(row)
    data.update(
        {
            "created_by": row.created_by,
            "updated_by": row.updated_by,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }
    )
    return data


def agent_to_dict(row: Agent) -> dict[str, Any]:
    data = agent_snapshot(row)
    data.update(
        {
            "created_by": row.created_by,
            "updated_by": row.updated_by,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }
    )
    return data


def config_version_to_dict(row: ConfigVersion) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "target_type": row.target_type,
        "target_id": str(row.target_id),
        "target_key": row.target_key,
        "version": row.version,
        "full_snapshot_json": dict(row.full_snapshot_json or {}),
        "diff_json": dict(row.diff_json or {}),
        "change_summary": row.change_summary,
        "created_by": row.created_by,
        "created_at": _iso(row.created_at),
    }


def _compute_diff(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    diff: dict[str, Any] = {"changed": {}, "added": [], "removed": []}
    for key in sorted(set(old) | set(new)):
        if key in ("updated_at", "created_at", "version", "deleted_at"):
            continue
        if key not in old:
            diff["added"].append(key)
        elif key not in new:
            diff["removed"].append(key)
        elif old.get(key) != new.get(key):
            diff["changed"][key] = {"from": old.get(key), "to": new.get(key)}
    return diff


async def _write_audit(
    session: AsyncSession,
    *,
    actor: str,
    action: str,
    target_type: str,
    target_id: str,
    detail: dict[str, Any] | None = None,
) -> None:
    session.add(
        OperationAuditLog(
            actor=str(actor or "admin"),
            action=action,
            target_type=target_type,
            target_id=target_id,
            detail=dict(detail or {}),
        )
    )


async def _get_version(
    session: AsyncSession,
    target_type: str,
    target_id: UUID,
    version: int,
) -> ConfigVersion | None:
    return (
        await session.execute(
            select(ConfigVersion).where(
                ConfigVersion.target_type == target_type,
                ConfigVersion.target_id == target_id,
                ConfigVersion.version == version,
            )
        )
    ).scalar_one_or_none()


async def list_config_versions(
    session: AsyncSession,
    *,
    target_type: str,
    target_id: UUID | str | None = None,
    target_key: str | None = None,
) -> list[ConfigVersion]:
    stmt = select(ConfigVersion).where(ConfigVersion.target_type == target_type)
    if target_id is not None:
        stmt = stmt.where(ConfigVersion.target_id == _uuid_or_none(target_id))
    if target_key is not None:
        stmt = stmt.where(ConfigVersion.target_key == target_key)
    return list(
        (await session.execute(stmt.order_by(ConfigVersion.version.asc()))).scalars().all()
    )


async def get_config_version_by_key(
    session: AsyncSession,
    *,
    target_type: str,
    target_key: str,
    version: int,
) -> ConfigVersion | None:
    return (
        await session.execute(
            select(ConfigVersion).where(
                ConfigVersion.target_type == target_type,
                ConfigVersion.target_key == target_key,
                ConfigVersion.version == version,
            )
        )
    ).scalar_one_or_none()


async def _validate_model_ref(
    session: AsyncSession, model_id: UUID | str | None, label: str
) -> UUID | None:
    if model_id in (None, ""):
        return None
    try:
        model_uuid = _uuid_or_none(model_id)
    except (ValueError, TypeError) as exc:
        raise ModelReferenceError(f"{label} 不是合法 Model ID") from exc
    model = await session.get(LLMModel, model_uuid) if model_uuid else None
    if model is None:
        raise ModelReferenceError(f"{label} 引用的 Model 不存在")
    if not model.enabled or model.delete_state in ("soft_deleted", "purged", "disabled"):
        raise ModelReferenceError(f"{label} 必须引用已启用的 Model")
    return model_uuid


def _validate_profile_fields(data: dict[str, Any]) -> None:
    validate_profile_payload(data)
    fallback = data.get("fallback_model_id")
    if fallback and data.get("primary_model_id") and str(fallback) == str(data.get("primary_model_id")):
        raise InvalidOverrideError("fallback_model_id", "profile", "主备模型不能相同")


async def create_profile(
    session: AsyncSession, data: dict[str, Any], *, actor: str = "admin"
) -> AgentProfile:
    key = str(data.get("key") or "").strip()
    if not key:
        raise InvalidOverrideError("key", "profile", "Profile key 不能为空")
    existing = (
        await session.execute(select(AgentProfile).where(AgentProfile.key == key))
    ).scalar_one_or_none()
    if existing is not None:
        raise ProfileKeyConflictError(key)
    _validate_profile_fields(data)
    if not data.get("primary_model_id"):
        raise ModelReferenceError("Profile 必须配置主模型")
    primary_id = await _validate_model_ref(session, data.get("primary_model_id"), "主模型")
    fallback_id = await _validate_model_ref(session, data.get("fallback_model_id"), "备用模型")
    row = AgentProfile(
        id=uuid4(),
        key=key,
        name=str(data.get("name") or key),
        description=data.get("description"),
        primary_model_id=primary_id,
        fallback_model_id=fallback_id,
        params=dict(data.get("params") or {}),
        budget=dict(data.get("budget") or {}),
        timeout_ms=data.get("timeout_ms"),
        retry_policy=dict(data.get("retry_policy") or {}),
        version=1,
        enabled=bool(data.get("enabled", True)),
        created_by=actor,
        updated_by=actor,
        created_at=_now(),
        updated_at=_now(),
    )
    session.add(row)
    await session.flush()
    snapshot = profile_snapshot(row)
    session.add(
        ConfigVersion(
            id=uuid4(),
            target_type="agent_profile",
            target_id=row.id,
            target_key=row.key,
            version=1,
            full_snapshot_json=snapshot,
            diff_json={},
            change_summary=str(data.get("change_summary") or "创建 Profile"),
            created_by=actor,
            created_at=_now(),
        )
    )
    await _write_audit(
        session,
        actor=actor,
        action="agent_profile.create",
        target_type="agent_profile",
        target_id=str(row.id),
        detail={"key": row.key, "version": 1},
    )
    await session.flush()
    return row


async def update_profile(
    session: AsyncSession,
    profile_id: UUID | str,
    data: dict[str, Any],
    *,
    actor: str = "admin",
    change_summary: str | None = None,
) -> AgentProfile:
    row = await session.get(AgentProfile, _uuid_or_none(profile_id))
    if row is None:
        raise AgentNotFoundError("Profile 不存在")
    if data.get("key") is not None and str(data["key"]) != row.key:
        raise ProfileKeyImmutableError("Profile key 不可修改")
    old_snapshot = profile_snapshot(row)
    _validate_profile_fields(data)
    if "primary_model_id" in data:
        if not data.get("primary_model_id"):
            raise ModelReferenceError("Profile 必须配置主模型")
        row.primary_model_id = await _validate_model_ref(session, data.get("primary_model_id"), "主模型")
    if "fallback_model_id" in data:
        row.fallback_model_id = await _validate_model_ref(session, data.get("fallback_model_id"), "备用模型")
    if row.primary_model_id and row.fallback_model_id == row.primary_model_id:
        raise InvalidOverrideError("fallback_model_id", "profile", "主备模型不能相同")
    if "name" in data and data["name"] is not None:
        row.name = str(data["name"])
    if "description" in data:
        row.description = data.get("description")
    if "params" in data and data["params"] is not None:
        row.params = dict(data["params"])
    if "budget" in data and data["budget"] is not None:
        row.budget = dict(data["budget"])
    if "timeout_ms" in data:
        row.timeout_ms = data.get("timeout_ms")
    if "retry_policy" in data and data["retry_policy"] is not None:
        row.retry_policy = dict(data["retry_policy"])
    if "enabled" in data and data["enabled"] is not None:
        row.enabled = bool(data["enabled"])
    row.version = int(row.version or 0) + 1
    row.updated_by = actor
    row.updated_at = _now()
    await session.flush()
    new_snapshot = profile_snapshot(row)
    session.add(
        ConfigVersion(
            id=uuid4(),
            target_type="agent_profile",
            target_id=row.id,
            target_key=row.key,
            version=row.version,
            full_snapshot_json=new_snapshot,
            diff_json=_compute_diff(old_snapshot, new_snapshot),
            change_summary=change_summary or "更新 Profile",
            created_by=actor,
            created_at=_now(),
        )
    )
    await _write_audit(
        session,
        actor=actor,
        action="agent_profile.update",
        target_type="agent_profile",
        target_id=str(row.id),
        detail={"key": row.key, "version": row.version},
    )
    await session.flush()
    return row


async def rollback_profile(
    session: AsyncSession,
    profile_id: UUID | str,
    target_version: int,
    *,
    actor: str = "admin",
) -> AgentProfile:
    row = await session.get(AgentProfile, _uuid_or_none(profile_id))
    if row is None:
        raise AgentNotFoundError("Profile 不存在")
    version_row = await _get_version(session, "agent_profile", row.id, int(target_version))
    if version_row is None:
        version_row = await get_config_version_by_key(
            session, target_type="agent_profile", target_key=row.key, version=int(target_version)
        )
    if version_row is None:
        raise VersionNotFoundError(f"Profile 版本 v{target_version} 不存在")
    snap = dict(version_row.full_snapshot_json or {})
    old_snapshot = profile_snapshot(row)
    if snap.get("name") is not None:
        row.name = str(snap["name"])
    row.description = snap.get("description")
    row.primary_model_id = await _validate_model_ref(session, snap.get("primary_model_id"), "主模型")
    row.fallback_model_id = await _validate_model_ref(session, snap.get("fallback_model_id"), "备用模型")
    row.params = dict(snap.get("params") or {})
    row.budget = dict(snap.get("budget") or {})
    row.timeout_ms = snap.get("timeout_ms")
    row.retry_policy = dict(snap.get("retry_policy") or {})
    if snap.get("enabled") is not None:
        row.enabled = bool(snap["enabled"])
    row.version = int(row.version or 0) + 1
    row.updated_by = actor
    row.updated_at = _now()
    await session.flush()
    new_snapshot = profile_snapshot(row)
    session.add(
        ConfigVersion(
            id=uuid4(),
            target_type="agent_profile",
            target_id=row.id,
            target_key=row.key,
            version=row.version,
            full_snapshot_json=new_snapshot,
            diff_json=_compute_diff(old_snapshot, new_snapshot),
            change_summary=f"回滚到 v{target_version}",
            created_by=actor,
            created_at=_now(),
        )
    )
    await _write_audit(
        session,
        actor=actor,
        action="agent_profile.rollback",
        target_type="agent_profile",
        target_id=str(row.id),
        detail={"key": row.key, "from_version": row.version - 1, "target_version": target_version},
    )
    await session.flush()
    return row


async def soft_delete_profile(
    session: AsyncSession, profile_id: UUID | str, *, actor: str = "admin"
) -> AgentProfile:
    row = await session.get(AgentProfile, _uuid_or_none(profile_id))
    if row is None:
        raise AgentNotFoundError("Profile 不存在")
    active_agents = (
        await session.execute(
            select(Agent).where(
                Agent.profile_id == row.id,
                Agent.deleted_at.is_(None),
                Agent.enabled.is_(True),
            )
        )
    ).scalars().all()
    if active_agents:
        raise ProfileInUseError("Profile 仍被启用的 Agent 引用，请先停用或删除 Agent")
    row.enabled = False
    row.deleted_at = _now()
    row.updated_by = actor
    row.updated_at = _now()
    await _write_audit(
        session,
        actor=actor,
        action="agent_profile.delete",
        target_type="agent_profile",
        target_id=str(row.id),
        detail={"key": row.key},
    )
    await session.flush()
    return row


def _validate_agent_fields(data: dict[str, Any]) -> None:
    validate_agent_payload(data)
    if "tools" in data and data.get("tools") is not None:
        validate_tool_whitelist(list(data.get("tools") or []))


async def _validate_profile_ref(session: AsyncSession, profile_id: Any) -> UUID | None:
    if profile_id in (None, ""):
        return None
    try:
        profile_uuid = _uuid_or_none(profile_id)
    except (ValueError, TypeError) as exc:
        raise InvalidOverrideError("profile_id", "agent", "Profile ID 无效") from exc
    profile = await session.get(AgentProfile, profile_uuid) if profile_uuid else None
    if profile is None or profile.deleted_at is not None:
        raise InvalidOverrideError("profile_id", "agent", "Profile 不存在或已删除")
    if not profile.enabled:
        raise InvalidOverrideError("profile_id", "agent", "Profile 已停用")
    return profile_uuid


async def create_agent(
    session: AsyncSession, data: dict[str, Any], *, actor: str = "admin"
) -> Agent:
    key = str(data.get("key") or "").strip()
    if not key:
        raise InvalidOverrideError("key", "agent", "Agent key 不能为空")
    existing = (
        await session.execute(select(Agent).where(Agent.key == key))
    ).scalar_one_or_none()
    if existing is not None:
        raise AgentKeyConflictError(key)
    _validate_agent_fields(data)
    profile_id = await _validate_profile_ref(session, data.get("profile_id"))
    from reqradar.cognitive_rt.domain.enums import TASK_ROLE_MODEL_ROLE, normalize_task_role

    role = normalize_task_role(data.get("role"))
    model_role = data.get("model_role") or TASK_ROLE_MODEL_ROLE.get(str(role or ""))
    row = Agent(
        id=uuid4(),
        key=key,
        name=str(data.get("name") or key),
        role=role,
        model_role=model_role,
        system_prompt=str(data.get("system_prompt") or ""),
        profile_id=profile_id,
        context_config=dict(data.get("context_config") or {}),
        tools=validate_tool_whitelist(list(data.get("tools") or [])),
        tools_mode=str(data.get("tools_mode") or "intersect"),
        run_params=dict(data.get("run_params") or {}),
        output_constraints=dict(data.get("output_constraints") or {}),
        allowed_override_fields=list(data.get("allowed_override_fields") or []),
        version=1,
        enabled=bool(data.get("enabled", True)),
        created_by=actor,
        updated_by=actor,
        created_at=_now(),
        updated_at=_now(),
    )
    session.add(row)
    await session.flush()
    snapshot = agent_snapshot(row)
    session.add(
        ConfigVersion(
            id=uuid4(),
            target_type="agent",
            target_id=row.id,
            target_key=row.key,
            version=1,
            full_snapshot_json=snapshot,
            diff_json={},
            change_summary=str(data.get("change_summary") or "创建 Agent"),
            created_by=actor,
            created_at=_now(),
        )
    )
    await _write_audit(
        session,
        actor=actor,
        action="agent.create",
        target_type="agent",
        target_id=str(row.id),
        detail={"key": row.key, "version": 1},
    )
    await session.flush()
    return row


async def update_agent(
    session: AsyncSession,
    agent_id: UUID | str,
    data: dict[str, Any],
    *,
    actor: str = "admin",
    change_summary: str | None = None,
) -> Agent:
    row = await session.get(Agent, _uuid_or_none(agent_id))
    if row is None:
        raise AgentNotFoundError("Agent 不存在")
    if data.get("key") is not None and str(data["key"]) != row.key:
        raise AgentKeyImmutableError("Agent key 不可修改")
    old_snapshot = agent_snapshot(row)
    _validate_agent_fields(data)
    if "profile_id" in data:
        row.profile_id = await _validate_profile_ref(session, data.get("profile_id"))
    if "name" in data and data["name"] is not None:
        row.name = str(data["name"])
    if "role" in data:
        from reqradar.cognitive_rt.domain.enums import TASK_ROLE_MODEL_ROLE, normalize_task_role

        row.role = normalize_task_role(data.get("role"))
        if not data.get("model_role") and not row.model_role:
            row.model_role = TASK_ROLE_MODEL_ROLE.get(str(row.role or ""))
    if "model_role" in data:
        row.model_role = data.get("model_role")
    if "system_prompt" in data and data["system_prompt"] is not None:
        row.system_prompt = str(data["system_prompt"])
    if "context_config" in data and data["context_config"] is not None:
        row.context_config = dict(data["context_config"])
    if "tools" in data and data["tools"] is not None:
        row.tools = validate_tool_whitelist(list(data["tools"]))
    if "tools_mode" in data and data["tools_mode"] is not None:
        row.tools_mode = str(data["tools_mode"])
    if "run_params" in data and data["run_params"] is not None:
        row.run_params = dict(data["run_params"])
    if "output_constraints" in data and data["output_constraints"] is not None:
        row.output_constraints = dict(data["output_constraints"])
    if "allowed_override_fields" in data and data["allowed_override_fields"] is not None:
        row.allowed_override_fields = list(data["allowed_override_fields"])
    if "enabled" in data and data["enabled"] is not None:
        row.enabled = bool(data["enabled"])
    row.version = int(row.version or 0) + 1
    row.updated_by = actor
    row.updated_at = _now()
    await session.flush()
    new_snapshot = agent_snapshot(row)
    session.add(
        ConfigVersion(
            id=uuid4(),
            target_type="agent",
            target_id=row.id,
            target_key=row.key,
            version=row.version,
            full_snapshot_json=new_snapshot,
            diff_json=_compute_diff(old_snapshot, new_snapshot),
            change_summary=change_summary or "更新 Agent",
            created_by=actor,
            created_at=_now(),
        )
    )
    await _write_audit(
        session,
        actor=actor,
        action="agent.update",
        target_type="agent",
        target_id=str(row.id),
        detail={"key": row.key, "version": row.version},
    )
    await session.flush()
    return row


async def rollback_agent(
    session: AsyncSession,
    agent_id: UUID | str,
    target_version: int,
    *,
    actor: str = "admin",
) -> Agent:
    row = await session.get(Agent, _uuid_or_none(agent_id))
    if row is None:
        raise AgentNotFoundError("Agent 不存在")
    version_row = await _get_version(session, "agent", row.id, int(target_version))
    if version_row is None:
        version_row = await get_config_version_by_key(
            session, target_type="agent", target_key=row.key, version=int(target_version)
        )
    if version_row is None:
        raise VersionNotFoundError(f"Agent 版本 v{target_version} 不存在")
    snap = dict(version_row.full_snapshot_json or {})
    old_snapshot = agent_snapshot(row)
    if snap.get("name") is not None:
        row.name = str(snap["name"])
    row.role = snap.get("role")
    row.model_role = snap.get("model_role")
    row.system_prompt = str(snap.get("system_prompt") or "")
    row.profile_id = await _validate_profile_ref(session, snap.get("profile_id"))
    row.context_config = dict(snap.get("context_config") or {})
    row.tools = validate_tool_whitelist(list(snap.get("tools") or []))
    row.tools_mode = str(snap.get("tools_mode") or "intersect")
    row.run_params = dict(snap.get("run_params") or {})
    row.output_constraints = dict(snap.get("output_constraints") or {})
    row.allowed_override_fields = list(snap.get("allowed_override_fields") or [])
    if snap.get("enabled") is not None:
        row.enabled = bool(snap["enabled"])
    row.version = int(row.version or 0) + 1
    row.updated_by = actor
    row.updated_at = _now()
    await session.flush()
    new_snapshot = agent_snapshot(row)
    session.add(
        ConfigVersion(
            id=uuid4(),
            target_type="agent",
            target_id=row.id,
            target_key=row.key,
            version=row.version,
            full_snapshot_json=new_snapshot,
            diff_json=_compute_diff(old_snapshot, new_snapshot),
            change_summary=f"回滚到 v{target_version}",
            created_by=actor,
            created_at=_now(),
        )
    )
    await _write_audit(
        session,
        actor=actor,
        action="agent.rollback",
        target_type="agent",
        target_id=str(row.id),
        detail={"key": row.key, "from_version": row.version - 1, "target_version": target_version},
    )
    await session.flush()
    return row


async def soft_delete_agent(
    session: AsyncSession, agent_id: UUID | str, *, actor: str = "admin"
) -> Agent:
    row = await session.get(Agent, _uuid_or_none(agent_id))
    if row is None:
        raise AgentNotFoundError("Agent 不存在")
    row.enabled = False
    row.deleted_at = _now()
    row.updated_by = actor
    row.updated_at = _now()
    await _write_audit(
        session,
        actor=actor,
        action="agent.delete",
        target_type="agent",
        target_id=str(row.id),
        detail={"key": row.key},
    )
    await session.flush()
    return row


async def get_agent_versions_by_key(
    session: AsyncSession, agent_key: str
) -> list[ConfigVersion]:
    """软删除后仍可通过 agent_key 识别历史版本。"""
    return await list_config_versions(session, target_type="agent", target_key=agent_key)
