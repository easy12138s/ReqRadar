"""Provider/Model/Agent/Profile 管理与 LLM 测试/观测的 BFF 路由与辅助逻辑。"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.kernel.models import (
    Agent,
    AgentProfile,
    AnalysisRunRecord,
    ExecutionSnapshot,
    LLMCallRecord,
    LLMModel,
    LLMPricingSnapshot,
    LLMProvider,
    OperationAuditLog,
)
from reqradar.llm import agents as agent_service
from reqradar.llm.contracts import (
    CapabilityDeclaration,
    ExecutionContext,
    LLMError,
    LLMErrorType,
    ModelRequest,
    merge_usage,
)
from reqradar.llm.crypto import (
    CryptoError,
    MasterKeyError,
    decrypt_provider_material,
    decrypt_secret,
    encrypt_secret,
    mask_last4,
)
from reqradar.llm.env_seed import (
    DEFAULT_MODEL_KEY,
    DEFAULT_PROVIDER_KEY,
)
from reqradar.llm.resolver import InvalidOverrideError, resolve_config
from reqradar.llm.runtime import LLMRuntime
from reqradar.llm.ssrf import (
    SSRFBlockedError,
    allowed_private_hosts_from_env,
    sanitize_custom_headers,
    validate_llm_url,
    validate_proxy_url,
)
from reqradar.llm.tool_manifest import UnknownToolError, load_tool_manifest

logger = logging.getLogger("services.api.llm_admin")


# ---------------------------------------------------------------------------
# Pydantic 请求模型
# ---------------------------------------------------------------------------


class ProviderCreate(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    protocol: str = Field(default="openai_compatible", max_length=32)
    base_url: str = Field(min_length=1, max_length=1000)
    api_key: str | None = Field(default=None, max_length=2000)
    headers: dict[str, str] | None = None
    proxy: str | None = Field(default=None, max_length=1000)
    enabled: bool = True


class ProviderUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    protocol: str | None = Field(default=None, max_length=32)
    base_url: str | None = Field(default=None, max_length=1000)
    api_key: str | None = Field(default=None, max_length=2000)
    headers: dict[str, str] | None = None
    proxy: str | None = Field(default=None, max_length=1000)
    enabled: bool | None = None


class ProviderCredentialsUpdate(BaseModel):
    api_key: str | None = Field(default=None, max_length=2000)
    headers: dict[str, str] | None = None
    proxy: str | None = Field(default=None, max_length=1000)


class ModelCreate(BaseModel):
    key: str = Field(min_length=1, max_length=100)
    provider_id: str
    name: str = Field(min_length=1, max_length=200)
    model_id: str = Field(min_length=1, max_length=200)
    capabilities: dict[str, Any] | None = None
    default_params: dict[str, Any] | None = None
    enabled: bool = True
    pricing: dict[str, Any] | None = None
    pricing_snapshots: list[dict[str, Any]] | None = None


class ModelUpdate(BaseModel):
    provider_id: str | None = None
    name: str | None = Field(default=None, max_length=200)
    model_id: str | None = Field(default=None, max_length=200)
    capabilities: dict[str, Any] | None = None
    default_params: dict[str, Any] | None = None
    enabled: bool | None = None
    pricing: dict[str, Any] | None = None
    pricing_snapshots: list[dict[str, Any]] | None = None


class PricingSnapshotCreate(BaseModel):
    currency: str = Field(min_length=1, max_length=8)
    input_price_per_1k: float | None = None
    output_price_per_1k: float | None = None
    cached_input_price_per_1k: float | None = None
    reasoning_price_per_1k: float | None = None
    is_free: bool = False
    effective_from: datetime | None = None
    effective_to: datetime | None = None


class LlmDraftTestRequest(BaseModel):
    provider: str = Field(default="custom", max_length=32)
    base_url: str = Field(default="", max_length=500)
    api_key: str = Field(default="", max_length=2000)
    model: str = Field(default="", max_length=200)
    test_type: str = Field(default="connection", max_length=32)


class ProviderTestRequest(BaseModel):
    model: str = Field(default="", max_length=200)
    test_type: str = Field(default="connection", max_length=32)


class CredentialRotateRequest(BaseModel):
    dry_run: bool = False


class ProfileCreate(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    primary_model_id: str
    fallback_model_id: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    budget: dict[str, Any] = Field(default_factory=dict)
    timeout_ms: int | None = Field(default=None, ge=1)
    retry_policy: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    change_summary: str | None = Field(default=None, max_length=255)


class ProfileUpdate(BaseModel):
    key: str | None = None
    name: str | None = Field(default=None, max_length=200)
    description: str | None = None
    primary_model_id: str | None = None
    fallback_model_id: str | None = None
    params: dict[str, Any] | None = None
    budget: dict[str, Any] | None = None
    timeout_ms: int | None = Field(default=None, ge=1)
    retry_policy: dict[str, Any] | None = None
    enabled: bool | None = None
    change_summary: str | None = Field(default=None, max_length=255)


class AgentCreate(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    role: str | None = Field(default=None, max_length=64)
    model_role: str | None = Field(default=None, max_length=32)
    system_prompt: str = ""
    profile_id: str | None = None
    context_config: dict[str, Any] = Field(default_factory=dict)
    tools: list[str] = Field(default_factory=list)
    tools_mode: str = Field(default="intersect", pattern="^(intersect|replace)$")
    run_params: dict[str, Any] = Field(default_factory=dict)
    output_constraints: dict[str, Any] = Field(default_factory=dict)
    allowed_override_fields: list[str] = Field(default_factory=list)
    enabled: bool = True
    change_summary: str | None = Field(default=None, max_length=255)


class AgentUpdate(BaseModel):
    key: str | None = None
    name: str | None = Field(default=None, max_length=200)
    role: str | None = Field(default=None, max_length=64)
    model_role: str | None = Field(default=None, max_length=32)
    system_prompt: str | None = None
    profile_id: str | None = None
    context_config: dict[str, Any] | None = None
    tools: list[str] | None = None
    tools_mode: str | None = Field(default=None, pattern="^(intersect|replace)$")
    run_params: dict[str, Any] | None = None
    output_constraints: dict[str, Any] | None = None
    allowed_override_fields: list[str] | None = None
    enabled: bool | None = None
    change_summary: str | None = Field(default=None, max_length=255)


class RollbackRequest(BaseModel):
    version: int = Field(ge=1)


# ---------------------------------------------------------------------------
# 通用辅助
# ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


def _uuid_or_404(value: str, label: str = "资源") -> UUID:
    try:
        return UUID(str(value))
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=404, detail=f"{label}不存在") from exc


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _master_key_error(exc: MasterKeyError) -> HTTPException:
    return HTTPException(
        status_code=400,
        detail={
            "error": {
                "code": "LLM_MASTER_KEY_NOT_CONFIGURED",
                "message": f"未配置有效主密钥，无法保存凭据: {exc}",
            }
        },
    )


def _ssrf_error(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=400,
        detail={"error": {"code": "INVALID_URL", "message": str(exc)}},
    )


def _validate_provider_connection_fields(
    base_url: str, headers: dict[str, str] | None, proxy: str | None
) -> None:
    try:
        validate_llm_url(base_url, label="LLM Base URL", allowed_private_hosts=allowed_private_hosts_from_env())
        if headers:
            sanitize_custom_headers(headers)
        if proxy:
            validate_proxy_url(proxy, allowed_private_hosts=allowed_private_hosts_from_env())
    except SSRFBlockedError as exc:
        raise _ssrf_error(exc) from exc


def _encrypt_json_secret(value: Any) -> dict[str, str]:
    return encrypt_secret(json.dumps(value, ensure_ascii=False))


def _encrypt_text_secret(value: str) -> dict[str, str]:
    return encrypt_secret(value)


def _decrypt_provider_row(row: LLMProvider) -> dict[str, Any]:
    credentials: dict[str, Any] = {}
    headers: dict[str, str] = {}
    proxy: str | None = None
    try:
        credentials, headers, proxy = decrypt_provider_material(
            credentials_encrypted=row.credentials_encrypted,
            headers_encrypted=row.headers_encrypted,
            proxy_encrypted=row.proxy_encrypted,
        )
    except (CryptoError, MasterKeyError, json.JSONDecodeError) as exc:
        logger.warning("Provider 凭据解密失败: %s", exc)
    return {
        "id": str(row.id),
        "key": row.key,
        "name": row.name,
        "protocol": row.protocol,
        "base_url": row.base_url,
        "credentials": credentials,
        "headers": headers,
        "proxy": proxy,
        "api_key_last4": row.api_key_last4,
    }


def provider_to_dict(row: LLMProvider, *, model_count: int | None = None) -> dict[str, Any]:
    data = {
        "id": str(row.id),
        "key": row.key,
        "name": row.name,
        "protocol": row.protocol,
        "base_url": row.base_url,
        "api_key_configured": bool(row.credentials_encrypted),
        "api_key_masked": mask_last4(row.api_key_last4),
        "last4": row.api_key_last4,
        "headers_configured": bool(row.headers_encrypted),
        "proxy_configured": bool(row.proxy_encrypted),
        "delete_state": row.delete_state,
        "enabled": row.enabled,
        "created_by": row.created_by,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }
    if model_count is not None:
        data["model_count"] = model_count
    return data


def model_to_dict(row: LLMModel) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "key": row.key,
        "provider_id": str(row.provider_id),
        "name": row.name,
        "model_id": row.model_id,
        "capabilities": dict(row.capabilities or {}),
        "default_params": dict(row.default_params or {}),
        "delete_state": row.delete_state,
        "enabled": row.enabled,
        "created_by": row.created_by,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def pricing_to_dict(row: LLMPricingSnapshot) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "model_id": str(row.model_id),
        "currency": row.currency,
        "input_price_per_1k": row.input_price_per_1k,
        "output_price_per_1k": row.output_price_per_1k,
        "cached_input_price_per_1k": row.cached_input_price_per_1k,
        "reasoning_price_per_1k": row.reasoning_price_per_1k,
        "is_free": row.is_free,
        "effective_from": _iso(row.effective_from),
        "effective_to": _iso(row.effective_to),
        "created_at": _iso(row.created_at),
    }


def call_to_dict(call: LLMCallRecord) -> dict[str, Any]:
    return {
        "call_id": str(call.call_id),
        "run_id": str(call.run_id),
        "task_type": call.task_type,
        "session_id": str(call.session_id) if call.session_id else None,
        "step_index": call.step_index,
        "attempt_index": call.attempt_index,
        "retry_of_call_id": str(call.retry_of_call_id) if call.retry_of_call_id else None,
        "fallback_of_call_id": str(call.fallback_of_call_id) if call.fallback_of_call_id else None,
        "call_snapshot_id": str(call.call_snapshot_id) if call.call_snapshot_id else None,
        "agent_id": str(call.agent_id) if call.agent_id else None,
        "agent_key": call.agent_key,
        "agent_version": call.agent_version,
        "profile_id": str(call.profile_id) if call.profile_id else None,
        "profile_version": call.profile_version,
        "provider_id": str(call.provider_id) if call.provider_id else None,
        "model_id": str(call.model_id) if call.model_id else None,
        "requested_model_id": call.requested_model_id,
        "actual_model_id": call.actual_model_id,
        "adapter_protocol": call.adapter_protocol,
        "status": call.status,
        "error_type": call.error_type,
        "error_code": call.error_code,
        "error_message": call.error_message,
        "http_status": call.http_status,
        "provider_request_id": call.provider_request_id,
        "usage": dict(call.usage or {}),
        "cache": dict(call.cache or {}),
        "io_meta": dict(call.io_meta or {}),
        "latency_ms": call.latency_ms,
        "ttft_ms": call.ttft_ms,
        "ttft_source": call.ttft_source,
        "degraded_params": dict(call.degraded_params or {}),
        "fallback_used": call.fallback_used,
        "fallback_reason": call.fallback_reason,
        "pricing_snapshot_id": str(call.pricing_snapshot_id) if call.pricing_snapshot_id else None,
        "cost_source": call.cost_source,
        "currency": call.currency,
        "input_cost": call.input_cost,
        "output_cost": call.output_cost,
        "cached_input_cost": call.cached_input_cost,
        "reasoning_cost": call.reasoning_cost,
        "total_cost": call.total_cost,
        "cost_reason": call.cost_reason,
        "started_at": _iso(call.started_at),
        "finished_at": _iso(call.finished_at),
        "created_at": _iso(call.created_at),
    }


def snapshot_ref_to_dict(snapshot: ExecutionSnapshot | None, snapshot_id: Any) -> dict[str, Any] | None:
    if snapshot is None and not snapshot_id:
        return None
    data: dict[str, Any] = {
        "snapshot_id": str(snapshot.snapshot_id) if snapshot else str(snapshot_id),
    }
    if snapshot is not None:
        data.update(
            {
                "snapshot_type": snapshot.snapshot_type,
                "model_config_hash": snapshot.model_config_hash,
                "provider_id": str(snapshot.provider_id) if snapshot.provider_id else None,
                "model_id": str(snapshot.model_id) if snapshot.model_id else None,
                "agent_key": snapshot.agent_key,
                "agent_version": snapshot.agent_version,
                "profile_version": snapshot.profile_version,
                "degraded_params": dict(snapshot.degraded_params or {}),
                "created_at": _iso(snapshot.created_at),
            }
        )
    return data


def run_to_dict(run: AnalysisRunRecord, calls: list[LLMCallRecord] | None = None) -> dict[str, Any]:
    call_list = list(calls or [])
    model_name = None
    if call_list:
        model_name = call_list[-1].actual_model_id or call_list[0].requested_model_id
    data = {
        "run_id": str(run.run_id),
        "session_id": str(run.session_id) if run.session_id else None,
        "task_type": run.task_type,
        "project_id": str(run.project_id) if run.project_id else None,
        "requirement_id": str(run.requirement_id) if run.requirement_id else None,
        "triggered_by": run.triggered_by,
        "agent_id": str(run.agent_id) if run.agent_id else None,
        "agent_key": run.agent_key,
        "agent_version": run.agent_version,
        "profile_id": str(run.profile_id) if run.profile_id else None,
        "profile_version": run.profile_version,
        "run_snapshot_id": str(run.run_snapshot_id) if run.run_snapshot_id else None,
        "primary_model_id": str(run.primary_model_id) if run.primary_model_id else None,
        "model": model_name,
        "status": run.status,
        "failure_reason": run.failure_reason,
        "error_code": run.error_code,
        "call_count": run.call_count,
        "retry_count": run.retry_count,
        "fallback_count": run.fallback_count,
        "usage": dict(run.usage or {}),
        "cost_total": dict(run.cost_total or {}),
        "duration_ms": run.duration_ms,
        "report_ref": dict(run.report_ref) if run.report_ref else None,
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "last_error_at": _iso(run.last_error_at),
        "created_at": _iso(run.created_at),
        "updated_at": _iso(run.updated_at),
    }
    if calls is not None:
        data["calls"] = [call_to_dict(call) for call in call_list]
    return data


_TASK_TYPES = {"requirement_analysis", "report_generation", "capability_test", "connection_test"}
_CALL_STATUSES = {"success", "error"}
_RUN_STATUSES = {"running", "succeeded", "failed", "partial", "cancelled"}


def _parse_query_time(value: str | None, label: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_FILTER", "message": f"{label} 不是合法 ISO 时间"}},
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _parse_query_uuid(value: str | None, label: str) -> UUID | None:
    if not value:
        return None
    try:
        return UUID(str(value))
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_FILTER", "message": f"{label} 不是合法 UUID"}},
        ) from exc


def _validate_common_filters(
    *,
    task_type: str | None,
    project_id: str | None,
    start_time: str | None,
    end_time: str | None,
) -> tuple[UUID | None, datetime | None, datetime | None]:
    project_uuid = _parse_query_uuid(project_id, "project_id")
    if task_type and task_type not in _TASK_TYPES:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_FILTER", "message": f"非法 task_type: {task_type}"}},
        )
    start = _parse_query_time(start_time, "start_time")
    end = _parse_query_time(end_time, "end_time")
    if start and end and start > end:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_FILTER", "message": "start_time 不能晚于 end_time"}},
        )
    return project_uuid, start, end


def _call_query_filters(
    *,
    project_uuid: UUID | None,
    agent_key: str | None,
    model: str | None,
    task_type: str | None,
    status: str | None,
    start: datetime | None,
    end: datetime | None,
    run_id: UUID | None = None,
    session_id: UUID | None = None,
) -> list[Any]:
    clauses: list[Any] = []
    if project_uuid is not None:
        clauses.append(AnalysisRunRecord.project_id == project_uuid)
    if agent_key:
        clauses.append(
            or_(LLMCallRecord.agent_key == agent_key, AnalysisRunRecord.agent_key == agent_key)
        )
    if model:
        clauses.append(
            or_(
                LLMCallRecord.requested_model_id == model,
                LLMCallRecord.actual_model_id == model,
            )
        )
    if task_type:
        clauses.append(LLMCallRecord.task_type == task_type)
    if status:
        if status not in _CALL_STATUSES:
            raise HTTPException(
                status_code=400,
                detail={"error": {"code": "INVALID_FILTER", "message": f"非法 status: {status}"}},
            )
        clauses.append(LLMCallRecord.status == status)
    if start is not None:
        clauses.append(LLMCallRecord.created_at >= start)
    if end is not None:
        clauses.append(LLMCallRecord.created_at <= end)
    if run_id is not None:
        clauses.append(LLMCallRecord.run_id == run_id)
    if session_id is not None:
        clauses.append(LLMCallRecord.session_id == session_id)
    return clauses


async def _query_calls(
    session: AsyncSession, clauses: list[Any], *, limit: int | None = None, offset: int = 0
) -> list[LLMCallRecord]:
    stmt = (
        select(LLMCallRecord)
        .join(AnalysisRunRecord, LLMCallRecord.run_id == AnalysisRunRecord.run_id)
        .where(*clauses)
        .order_by(LLMCallRecord.created_at.desc(), LLMCallRecord.call_id.asc())
    )
    if limit is not None:
        stmt = stmt.limit(limit).offset(offset)
    return list((await session.execute(stmt)).scalars().all())


async def _count_calls(session: AsyncSession, clauses: list[Any]) -> int:
    stmt = (
        select(func.count())
        .select_from(LLMCallRecord)
        .join(AnalysisRunRecord, LLMCallRecord.run_id == AnalysisRunRecord.run_id)
        .where(*clauses)
    )
    return int((await session.execute(stmt)).scalar_one())


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = str(value)
    if text and text[0] in ("=", "+", "-", "@"):
        return "'" + text
    return text


def _csv_response(filename: str, header: list[str], rows: list[list[Any]]) -> Response:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_csv_cell(cell) for cell in row])
    return Response(
        content=buffer.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


CALL_EXPORT_HEADER = [
    "call_id", "run_id", "task_type", "session_id", "step_index", "attempt_index",
    "retry_of_call_id", "fallback_of_call_id", "fallback_used", "fallback_reason",
    "agent_key", "agent_version", "profile_version", "provider_id",
    "requested_model_id", "actual_model_id", "adapter_protocol", "status",
    "error_type", "error_code", "http_status", "provider_request_id",
    "input_tokens", "output_tokens", "cached_input_tokens", "reasoning_tokens", "total_tokens",
    "cache", "input_chars", "output_chars", "input_hash", "output_hash",
    "latency_ms", "ttft_ms", "ttft_source", "pricing_snapshot_id", "cost_source",
    "currency", "input_cost", "output_cost", "cached_input_cost", "reasoning_cost",
    "total_cost", "degraded_params", "call_snapshot_id", "created_at", "started_at", "finished_at",
]


def _call_export_row(call: LLMCallRecord) -> list[Any]:
    usage = dict(call.usage or {})
    io_meta = dict(call.io_meta or {})
    return [
        call.call_id, call.run_id, call.task_type, call.session_id, call.step_index,
        call.attempt_index, call.retry_of_call_id, call.fallback_of_call_id,
        call.fallback_used, call.fallback_reason, call.agent_key, call.agent_version,
        call.profile_version, call.provider_id, call.requested_model_id, call.actual_model_id,
        call.adapter_protocol, call.status, call.error_type, call.error_code, call.http_status,
        call.provider_request_id, usage.get("input_tokens"), usage.get("output_tokens"),
        usage.get("cached_input_tokens"), usage.get("reasoning_tokens"), usage.get("total_tokens"),
        call.cache, io_meta.get("input_chars"), io_meta.get("output_chars"),
        io_meta.get("input_hash"), io_meta.get("output_hash"), call.latency_ms, call.ttft_ms,
        call.ttft_source, call.pricing_snapshot_id, call.cost_source, call.currency,
        call.input_cost, call.output_cost, call.cached_input_cost, call.reasoning_cost,
        call.total_cost, call.degraded_params, call.call_snapshot_id, call.created_at,
        call.started_at, call.finished_at,
    ]


RUN_EXPORT_HEADER = [
    "run_id", "session_id", "task_type", "project_id", "agent_key", "agent_version",
    "profile_version", "status", "failure_reason", "error_code", "call_count",
    "retry_count", "fallback_count", "input_tokens", "output_tokens", "cached_input_tokens",
    "reasoning_tokens", "total_tokens", "cost_total", "unpriced_call_count",
    "duration_ms", "run_snapshot_id", "created_at", "started_at", "finished_at",
]


def _run_export_row(run: AnalysisRunRecord) -> list[Any]:
    usage = dict(run.usage or {})
    cost_total = dict(run.cost_total or {})
    return [
        run.run_id, run.session_id, run.task_type, run.project_id, run.agent_key,
        run.agent_version, run.profile_version, run.status, run.failure_reason, run.error_code,
        run.call_count, run.retry_count, run.fallback_count, usage.get("input_tokens"),
        usage.get("output_tokens"), usage.get("cached_input_tokens"), usage.get("reasoning_tokens"),
        usage.get("total_tokens"), cost_total, cost_total.get("unpriced_call_count", 0),
        run.duration_ms, run.run_snapshot_id, run.created_at, run.started_at, run.finished_at,
    ]


async def _attach_snapshot_refs(session: AsyncSession, calls: list[LLMCallRecord]) -> list[dict[str, Any]]:
    items = [call_to_dict(call) for call in calls]
    snapshot_ids = {call.call_snapshot_id for call in calls if call.call_snapshot_id is not None}
    snapshots: dict[str, ExecutionSnapshot] = {}
    if snapshot_ids:
        rows = (
            await session.execute(
                select(ExecutionSnapshot).where(
                    ExecutionSnapshot.snapshot_id.in_(list(snapshot_ids))
                )
            )
        ).scalars().all()
        snapshots = {str(row.snapshot_id): row for row in rows}
    for item, call in zip(items, calls):
        item["snapshot_ref"] = snapshot_ref_to_dict(
            snapshots.get(str(call.call_snapshot_id)) if call.call_snapshot_id else None,
            call.call_snapshot_id,
        )
    return items


async def session_execution_trace(session: AsyncSession, session_id: str) -> dict[str, Any]:
    try:
        session_uuid = UUID(str(session_id))
    except (ValueError, TypeError):
        return {"session_id": session_id, "runs": [], "total": 0}
    runs = list(
        (
            await session.execute(
                select(AnalysisRunRecord)
                .where(AnalysisRunRecord.session_id == session_uuid)
                .order_by(AnalysisRunRecord.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    result_runs: list[dict[str, Any]] = []
    calls_by_run: dict[str, list[LLMCallRecord]] = {}
    all_calls: list[LLMCallRecord] = []
    for run in runs:
        calls = list(
            (
                await session.execute(
                    select(LLMCallRecord)
                    .where(LLMCallRecord.run_id == run.run_id)
                    .order_by(LLMCallRecord.created_at.asc(), LLMCallRecord.attempt_index.asc())
                )
            )
            .scalars()
            .all()
        )
        calls_by_run[str(run.run_id)] = calls
        all_calls.extend(calls)
        result_runs.append(run_to_dict(run, calls))
    snapshot_ids = {
        snapshot_id
        for snapshot_id in (
            [run.run_snapshot_id for run in runs]
            + [call.call_snapshot_id for call in all_calls]
        )
        if snapshot_id is not None
    }
    snapshots: dict[str, ExecutionSnapshot] = {}
    if snapshot_ids:
        rows = (
            await session.execute(
                select(ExecutionSnapshot).where(
                    ExecutionSnapshot.snapshot_id.in_(list(snapshot_ids))
                )
            )
        ).scalars().all()
        snapshots = {str(row.snapshot_id): row for row in rows}
    for run_data, run in zip(result_runs, runs):
        run_data["snapshot_ref"] = snapshot_ref_to_dict(
            snapshots.get(str(run.run_snapshot_id)) if run.run_snapshot_id else None,
            run.run_snapshot_id,
        )
        for call_data, call in zip(run_data.get("calls", []), calls_by_run.get(str(run.run_id), [])):
            call_data["snapshot_ref"] = snapshot_ref_to_dict(
                snapshots.get(str(call.call_snapshot_id)) if call.call_snapshot_id else None,
                call.call_snapshot_id,
            )
    return {"session_id": str(session_uuid), "runs": result_runs, "total": len(result_runs)}


def _normalize_capabilities(capabilities: dict[str, Any] | None) -> dict[str, Any]:
    data = dict(capabilities or {})
    if not data:
        return CapabilityDeclaration().to_dict()
    if not data.get("structured_output_kind"):
        data["structured_output_kind"] = "prompt_json"
    return data


async def write_audit(
    session: AsyncSession,
    *,
    actor: str,
    action: str,
    target_type: str,
    target_id: str | None,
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


def _actor_of(user: dict[str, Any]) -> str:
    return str(user.get("username") or user.get("user_id") or "admin")


async def _create_pricing_snapshot(
    session: AsyncSession,
    model_id: UUID,
    payload: dict[str, Any],
) -> LLMPricingSnapshot:
    effective_from = payload.get("effective_from") or _now()
    if isinstance(effective_from, str):
        effective_from = datetime.fromisoformat(effective_from.replace("Z", "+00:00"))
    effective_to = payload.get("effective_to")
    if isinstance(effective_to, str) and effective_to:
        effective_to = datetime.fromisoformat(effective_to.replace("Z", "+00:00"))
    if effective_from.tzinfo is None:
        effective_from = effective_from.replace(tzinfo=UTC)
    if effective_to is not None and effective_to.tzinfo is None:
        effective_to = effective_to.replace(tzinfo=UTC)
    if effective_to is not None and effective_to <= effective_from:
        raise HTTPException(status_code=400, detail="effective_to 必须晚于 effective_from")
    snapshot = LLMPricingSnapshot(
        id=uuid4(),
        model_id=model_id,
        currency=str(payload.get("currency") or "USD").strip().upper()[:8],
        input_price_per_1k=payload.get("input_price_per_1k"),
        output_price_per_1k=payload.get("output_price_per_1k"),
        cached_input_price_per_1k=payload.get("cached_input_price_per_1k"),
        reasoning_price_per_1k=payload.get("reasoning_price_per_1k"),
        is_free=bool(payload.get("is_free", False)),
        effective_from=effective_from,
        effective_to=effective_to,
        created_at=_now(),
    )
    session.add(snapshot)
    await session.flush()
    return snapshot


# ---------------------------------------------------------------------------
# Runtime 测试执行
# ---------------------------------------------------------------------------


async def run_test_call(
    session: AsyncSession,
    *,
    task_type: str,
    provider_cfg: dict[str, Any],
    model_cfg: dict[str, Any],
    user: dict[str, Any],
    messages: list[dict[str, Any]] | None = None,
    request_overrides: dict[str, Any] | None = None,
    response_format: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """通过统一 Runtime 执行连接/能力测试并写入系统 run/call 记录。"""
    context = ExecutionContext(
        run_id=str(uuid4()),
        task_type=task_type,
        project_id=None,
        session_id=None,
        triggered_by=_actor_of(user),
    )
    runtime = LLMRuntime(session)
    frozen = await runtime.create_run(
        context,
        provider=provider_cfg,
        model=model_cfg,
        profile={"params": {}, "retry_policy": {"max_retries": 0}, "budget": {}},
    )
    request = ModelRequest(
        model_id=str(model_cfg.get("model_id") or ""),
        messages=messages or [{"role": "user", "content": "ping"}],
        max_output_tokens=32,
        temperature=0,
        response_format=response_format,
    )
    started = time.perf_counter()
    try:
        result = await runtime.invoke(
            context, request, request_overrides=request_overrides or {"temperature": 0}
        )
    except LLMError as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        await runtime.finish_run(
            frozen.run_id,
            status="failed",
            failure_reason=exc.error_code or exc.error_type,
            error_code=exc.error_code,
            duration_ms=elapsed_ms,
        )
        return {
            "ok": False,
            "message": _friendly_test_error(exc),
            "error_type": exc.error_type,
            "error_code": exc.error_code,
            "run_id": frozen.run_id,
            "call_ids": [str(c.call_id) for c in getattr(exc, "_calls", [])],
        }
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    await runtime.finish_run(frozen.run_id, status="succeeded", duration_ms=elapsed_ms)
    latency = result.adapter_meta.latency_ms if result.adapter_meta else elapsed_ms
    return {
        "ok": True,
        "message": "连接成功" if task_type == "connection_test" else "能力测试成功",
        "latency_ms": latency if latency is not None else elapsed_ms,
        "run_id": frozen.run_id,
        "call_ids": [str(c.call_id) for c in result.calls],
        "content_preview": (result.content or "")[:200],
    }


def _friendly_test_error(exc: LLMError) -> str:
    if exc.error_type == LLMErrorType.AUTH_ERROR.value:
        return "API Key 无效"
    if exc.error_type == LLMErrorType.TIMEOUT_ERROR.value:
        return "连接超时"
    if exc.error_type == LLMErrorType.CONNECTION_ERROR.value:
        if exc.error_code == "ssrf_blocked":
            return exc.message or "目标地址不允许访问"
        return "无法连接到目标服务"
    if exc.http_status is not None and exc.http_status >= 400:
        return f"下游返回 {exc.http_status}: {exc.message[:200]}"
    return exc.message or exc.error_type


async def _draft_llm_test(
    session: AsyncSession,
    req: LlmDraftTestRequest,
    user: dict[str, Any],
) -> dict[str, Any]:
    configured_base = os.environ.get("LLM_BASE_URL", "").strip()
    configured_key = os.environ.get("LLM_API_KEY", "").strip()
    requested_base = (req.base_url or configured_base).strip()
    model = (req.model or os.environ.get("LLM_MODEL", "")).strip()
    if not requested_base or not model:
        return {"ok": False, "message": "请先填写 Base URL 和模型名"}
    api_key = (req.api_key or "").strip()
    if not api_key:
        if not configured_key:
            return {"ok": False, "message": "未配置 API Key，请填写或配置环境变量 LLM_API_KEY"}
        if not configured_base or requested_base.rstrip("/") != configured_base.rstrip("/"):
            return {
                "ok": False,
                "message": "使用环境变量 API Key 时仅允许测试当前配置的 Base URL，请显式填写 API Key",
            }
        api_key = configured_key
    try:
        validated_base = validate_llm_url(
            requested_base,
            label="LLM Base URL",
            allowed_private_hosts=allowed_private_hosts_from_env(),
        )
    except SSRFBlockedError as exc:
        raise _ssrf_error(exc) from exc
    provider_cfg = {
        "protocol": "openai_compatible",
        "base_url": validated_base,
        "credentials": {"api_key": api_key},
        "headers": {},
        "proxy": None,
    }
    model_cfg = {
        "model_id": model,
        # 草稿测试不假定模型支持思考，避免全局 LLM_REASONING_EFFORT 注入导致误报。
        "capabilities": CapabilityDeclaration(
            supports_tool_calling=False,
            structured_output_kind="prompt_json",
            thinking_kind="none",
        ).to_dict(),
        "default_params": {},
    }
    task_type = "capability_test" if req.test_type == "capability" else "connection_test"
    result = await run_test_call(
        session,
        task_type=task_type,
        provider_cfg=provider_cfg,
        model_cfg=model_cfg,
        user=user,
    )
    return result


async def get_default_llm_entities(
    session: AsyncSession,
) -> tuple[LLMProvider | None, LLMModel | None]:
    provider = (
        await session.execute(select(LLMProvider).where(LLMProvider.key == DEFAULT_PROVIDER_KEY))
    ).scalar_one_or_none()
    model = (
        await session.execute(select(LLMModel).where(LLMModel.key == DEFAULT_MODEL_KEY))
    ).scalar_one_or_none()
    return provider, model


async def bridge_llm_settings(
    session: AsyncSession,
    user: dict[str, Any],
    llm_payload: dict[str, Any],
) -> tuple[LLMProvider, LLMModel]:
    """设置页 llm.* 桥接到默认 Provider/Model 与加密凭据（不提交事务）。"""
    provider, model = await get_default_llm_entities(session)
    now = _now()
    base_url = str(llm_payload.get("base_url") or "").strip().rstrip("/")
    model_name = str(llm_payload.get("model") or "").strip()
    temperature = llm_payload.get("temperature")
    max_tokens = llm_payload.get("max_tokens")
    if provider is None:
        provider = LLMProvider(
            key=DEFAULT_PROVIDER_KEY,
            name="Default Provider",
            protocol="openai_compatible",
            base_url=base_url or os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1"),
            delete_state="active",
            enabled=True,
            created_by=_actor_of(user),
        )
        session.add(provider)
        await session.flush()
    elif base_url:
        provider.base_url = base_url
    provider.updated_at = now
    api_key = llm_payload.get("api_key")
    if api_key:
        try:
            provider.credentials_encrypted = _encrypt_json_secret({"api_key": str(api_key)})
            provider.api_key_last4 = str(api_key)[-4:]
        except MasterKeyError as exc:
            raise _master_key_error(exc) from exc
        await write_audit(
            session,
            actor=_actor_of(user),
            action="llm_provider.credentials.update",
            target_type="llm_provider",
            target_id=str(provider.id),
            detail={"source": "settings", "api_key_masked": mask_last4(provider.api_key_last4)},
        )
    if model is None:
        model = LLMModel(
            key=DEFAULT_MODEL_KEY,
            provider_id=provider.id,
            name=model_name or "Default Chat",
            model_id=model_name or os.environ.get("LLM_MODEL", "gpt-4o-mini"),
            capabilities=_normalize_capabilities(
                {
                    "supports_tool_calling": True,
                    "thinking_kind": "reasoning_effort",
                    "requires_reasoning_content_passthrough": True,
                    "max_tokens_includes_reasoning": True,
                }
            ),
            default_params={},
            delete_state="active",
            enabled=True,
            created_by=_actor_of(user),
        )
        session.add(model)
        await session.flush()
    else:
        if model_name:
            model.model_id = model_name
            model.name = model_name
        if provider and model.provider_id != provider.id:
            model.provider_id = provider.id
    default_params = dict(model.default_params or {})
    if temperature is not None:
        default_params["temperature"] = float(temperature)
    if max_tokens is not None:
        default_params["max_output_tokens"] = int(max_tokens)
    model.default_params = default_params
    model.updated_at = now
    await write_audit(
        session,
        actor=_actor_of(user),
        action="llm_settings.update",
        target_type="llm_model",
        target_id=str(model.id),
        detail={"model_id": model.model_id, "base_url": provider.base_url},
    )
    return provider, model


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


def build_llm_admin_router(
    *,
    current_user_dep: Any,
    db_session_dep: Any,
    require_admin_fn: Any,
) -> APIRouter:
    router = APIRouter(prefix="/api/v2/llm", tags=["llm-admin"])

    async def _require_admin(user: dict = Depends(current_user_dep)) -> dict:
        require_admin_fn(user)
        return user

    AdminUser = Depends(_require_admin)
    DBSession = Depends(db_session_dep)

    # ── Provider ──────────────────────────────────────────────────────

    @router.get("/providers")
    async def list_providers(
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
        include_deleted: bool = Query(default=False),
        q: str | None = Query(default=None),
    ) -> dict[str, Any]:
        stmt = select(LLMProvider)
        if not include_deleted:
            stmt = stmt.where(LLMProvider.delete_state.notin_(["soft_deleted", "purged"]))
        if q:
            stmt = stmt.where(LLMProvider.name.ilike(f"%{q}%"))
        rows = list((await session.execute(stmt.order_by(LLMProvider.created_at.asc()))).scalars().all())
        counts = dict(
            (
                await session.execute(
                    select(LLMModel.provider_id, func.count())
                    .where(LLMModel.delete_state.notin_(["soft_deleted", "purged"]))
                    .group_by(LLMModel.provider_id)
                )
            ).all()
        )
        return {
            "items": [provider_to_dict(row, model_count=int(counts.get(row.id, 0))) for row in rows],
            "total": len(rows),
        }

    @router.post("/providers", status_code=201)
    async def create_provider(
        body: ProviderCreate,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        existing = (
            await session.execute(select(LLMProvider).where(LLMProvider.key == body.key))
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail={"error": {"code": "PROVIDER_KEY_CONFLICT", "message": "Provider key 已存在"}})
        _validate_provider_connection_fields(body.base_url, body.headers, body.proxy)
        credentials_encrypted = None
        api_key_last4 = None
        headers_encrypted = None
        proxy_encrypted = None
        try:
            if body.api_key:
                credentials_encrypted = _encrypt_json_secret({"api_key": body.api_key})
                api_key_last4 = body.api_key[-4:]
            if body.headers:
                headers_encrypted = _encrypt_json_secret(sanitize_custom_headers(body.headers))
            if body.proxy:
                proxy_encrypted = _encrypt_text_secret(body.proxy)
        except MasterKeyError as exc:
            raise _master_key_error(exc) from exc
        row = LLMProvider(
            key=body.key,
            name=body.name,
            protocol=body.protocol,
            base_url=body.base_url.rstrip("/"),
            credentials_encrypted=credentials_encrypted,
            headers_encrypted=headers_encrypted,
            proxy_encrypted=proxy_encrypted,
            api_key_last4=api_key_last4,
            delete_state="active",
            enabled=body.enabled,
            created_by=_actor_of(user),
        )
        session.add(row)
        await session.flush()
        await write_audit(
            session,
            actor=_actor_of(user),
            action="llm_provider.create",
            target_type="llm_provider",
            target_id=str(row.id),
            detail={"key": row.key, "name": row.name, "base_url": row.base_url, "api_key_masked": mask_last4(api_key_last4)},
        )
        await session.commit()
        return provider_to_dict(row, model_count=0)

    @router.get("/providers/{provider_id}")
    async def get_provider(
        provider_id: str,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        row = await session.get(LLMProvider, _uuid_or_404(provider_id, "Provider"))
        if row is None:
            raise HTTPException(status_code=404, detail="Provider 不存在")
        return provider_to_dict(row)

    @router.put("/providers/{provider_id}")
    async def update_provider(
        provider_id: str,
        body: ProviderUpdate,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        row = await session.get(LLMProvider, _uuid_or_404(provider_id, "Provider"))
        if row is None:
            raise HTTPException(status_code=404, detail="Provider 不存在")
        new_base = body.base_url if body.base_url is not None else row.base_url
        new_headers = body.headers if body.headers is not None else None
        new_proxy = body.proxy if body.proxy is not None else None
        if body.base_url is not None or body.headers is not None or body.proxy is not None:
            _validate_provider_connection_fields(new_base, new_headers, new_proxy)
        try:
            if body.api_key is not None and body.api_key != "":
                row.credentials_encrypted = _encrypt_json_secret({"api_key": body.api_key})
                row.api_key_last4 = body.api_key[-4:]
                await write_audit(
                    session,
                    actor=_actor_of(user),
                    action="llm_provider.credentials.update",
                    target_type="llm_provider",
                    target_id=str(row.id),
                    detail={"api_key_masked": mask_last4(row.api_key_last4)},
                )
            if body.headers is not None:
                row.headers_encrypted = _encrypt_json_secret(sanitize_custom_headers(body.headers))
            if body.proxy is not None:
                row.proxy_encrypted = _encrypt_text_secret(body.proxy) if body.proxy else None
        except MasterKeyError as exc:
            raise _master_key_error(exc) from exc
        if body.name is not None:
            row.name = body.name
        if body.protocol is not None:
            row.protocol = body.protocol
        if body.base_url is not None:
            row.base_url = body.base_url.rstrip("/")
        if body.enabled is not None:
            row.enabled = bool(body.enabled)
            if row.delete_state == "disabled" and row.enabled:
                row.delete_state = "active"
            elif row.delete_state == "active" and not row.enabled:
                row.delete_state = "disabled"
        if row.delete_state in ("soft_deleted", "purged"):
            raise HTTPException(status_code=409, detail={"error": {"code": "PROVIDER_DELETED", "message": "已删除的 Provider 不可修改"}})
        row.updated_at = _now()
        await write_audit(
            session,
            actor=_actor_of(user),
            action="llm_provider.update",
            target_type="llm_provider",
            target_id=str(row.id),
            detail={"key": row.key, "enabled": row.enabled},
        )
        await session.commit()
        return provider_to_dict(row)

    @router.put("/providers/{provider_id}/credentials")
    async def update_provider_credentials(
        provider_id: str,
        body: ProviderCredentialsUpdate,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        row = await session.get(LLMProvider, _uuid_or_404(provider_id, "Provider"))
        if row is None:
            raise HTTPException(status_code=404, detail="Provider 不存在")
        if row.delete_state in ("soft_deleted", "purged"):
            raise HTTPException(
                status_code=409,
                detail={"error": {"code": "PROVIDER_DELETED", "message": "已删除的 Provider 不可修改"}},
            )
        try:
            if body.api_key is not None:
                if body.api_key:
                    row.credentials_encrypted = _encrypt_json_secret({"api_key": body.api_key})
                    row.api_key_last4 = body.api_key[-4:]
                else:
                    row.credentials_encrypted = None
                    row.api_key_last4 = None
            if body.headers is not None:
                row.headers_encrypted = (
                    _encrypt_json_secret(sanitize_custom_headers(body.headers))
                    if body.headers
                    else None
                )
            if body.proxy is not None:
                if body.proxy:
                    try:
                        validate_proxy_url(body.proxy, allowed_private_hosts=allowed_private_hosts_from_env())
                    except SSRFBlockedError as exc:
                        raise _ssrf_error(exc) from exc
                    row.proxy_encrypted = _encrypt_text_secret(body.proxy)
                else:
                    row.proxy_encrypted = None
        except MasterKeyError as exc:
            raise _master_key_error(exc) from exc
        row.updated_at = _now()
        await write_audit(
            session,
            actor=_actor_of(user),
            action="llm_provider.credentials.update",
            target_type="llm_provider",
            target_id=str(row.id),
            detail={"api_key_masked": mask_last4(row.api_key_last4)},
        )
        await session.commit()
        return provider_to_dict(row)

    @router.post("/providers/{provider_id}/enable")
    async def enable_provider(
        provider_id: str, session: AsyncSession = DBSession, user: dict = AdminUser
    ) -> dict[str, Any]:
        row = await session.get(LLMProvider, _uuid_or_404(provider_id, "Provider"))
        if row is None:
            raise HTTPException(status_code=404, detail="Provider 不存在")
        if row.delete_state in ("soft_deleted", "purged"):
            raise HTTPException(status_code=409, detail="已删除的 Provider 不可启用")
        row.enabled = True
        row.delete_state = "active"
        row.updated_at = _now()
        await write_audit(session, actor=_actor_of(user), action="llm_provider.enable", target_type="llm_provider", target_id=str(row.id))
        await session.commit()
        return provider_to_dict(row)

    @router.post("/providers/{provider_id}/disable")
    async def disable_provider(
        provider_id: str, session: AsyncSession = DBSession, user: dict = AdminUser
    ) -> dict[str, Any]:
        row = await session.get(LLMProvider, _uuid_or_404(provider_id, "Provider"))
        if row is None:
            raise HTTPException(status_code=404, detail="Provider 不存在")
        row.enabled = False
        if row.delete_state == "active":
            row.delete_state = "disabled"
        row.updated_at = _now()
        await write_audit(session, actor=_actor_of(user), action="llm_provider.disable", target_type="llm_provider", target_id=str(row.id))
        await session.commit()
        return provider_to_dict(row)

    @router.delete("/providers/{provider_id}")
    async def delete_provider(
        provider_id: str,
        purge: bool = Query(default=False),
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        row = await session.get(LLMProvider, _uuid_or_404(provider_id, "Provider"))
        if row is None:
            raise HTTPException(status_code=404, detail="Provider 不存在")
        if purge:
            call_ref = (
                await session.execute(
                    select(func.count()).select_from(LLMCallRecord).where(LLMCallRecord.provider_id == row.id)
                )
            ).scalar_one()
            model_ref = (
                await session.execute(
                    select(func.count()).select_from(LLMModel).where(LLMModel.provider_id == row.id)
                )
            ).scalar_one()
            if call_ref or model_ref:
                raise HTTPException(
                    status_code=409,
                    detail={"error": {"code": "PROVIDER_IN_USE", "message": "Provider 存在历史执行引用或 Model，禁止物理删除"}},
                )
            await write_audit(session, actor=_actor_of(user), action="llm_provider.purge", target_type="llm_provider", target_id=str(row.id))
            await session.delete(row)
            await session.commit()
            return {"id": provider_id, "purged": True}
        active_models = (
            await session.execute(
                select(LLMModel).where(
                    LLMModel.provider_id == row.id,
                    LLMModel.delete_state.notin_(["soft_deleted", "purged"]),
                )
            )
        ).scalars().all()
        if active_models:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": {
                        "code": "PROVIDER_IN_USE",
                        "message": "Provider 仍被 Model 引用，请先移除或停用引用它的 Model",
                    }
                },
            )
        row.delete_state = "soft_deleted"
        row.enabled = False
        row.updated_at = _now()
        await write_audit(session, actor=_actor_of(user), action="llm_provider.delete", target_type="llm_provider", target_id=str(row.id))
        await session.commit()
        return provider_to_dict(row)

    @router.post("/providers/{provider_id}/test")
    async def test_provider(
        provider_id: str,
        body: ProviderTestRequest | None = None,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        row = await session.get(LLMProvider, _uuid_or_404(provider_id, "Provider"))
        if row is None:
            raise HTTPException(status_code=404, detail="Provider 不存在")
        if row.delete_state in ("soft_deleted", "purged"):
            raise HTTPException(status_code=409, detail="已删除的 Provider 不可测试")
        model_name = (body.model if body else "") or ""
        model_row = None
        if model_name:
            model_row = (
                await session.execute(
                    select(LLMModel)
                    .where(
                        LLMModel.provider_id == row.id,
                        LLMModel.model_id == model_name,
                        LLMModel.delete_state.notin_(["soft_deleted", "purged"]),
                    )
                    .order_by(LLMModel.created_at.asc())
                )
            ).scalars().first()
        else:
            model_row = (
                await session.execute(
                    select(LLMModel)
                    .where(
                        LLMModel.provider_id == row.id,
                        LLMModel.delete_state.notin_(["soft_deleted", "purged"]),
                    )
                    .order_by(LLMModel.created_at.asc())
                )
            ).scalars().first()
            if model_row is None:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": {
                            "code": "PROVIDER_MODEL_REQUIRED",
                            "message": "Provider 尚未配置 Model，请先创建 Model 后再测试连接或显式指定模型名",
                        }
                    },
                )
            model_name = model_row.model_id
        provider_cfg = _decrypt_provider_row(row)
        model_cfg = {
            "id": str(model_row.id) if model_row else None,
            "model_id": model_name,
            "capabilities": dict(model_row.capabilities or {})
            if model_row
            else CapabilityDeclaration(supports_tool_calling=False, thinking_kind="none").to_dict(),
            "default_params": dict(model_row.default_params or {}) if model_row else {},
        }
        task_type = "capability_test" if body and body.test_type == "capability" else "connection_test"
        return await run_test_call(
            session,
            task_type=task_type,
            provider_cfg=provider_cfg,
            model_cfg=model_cfg,
            user=user,
        )

    # ── Model ─────────────────────────────────────────────────────────

    @router.get("/models")
    async def list_models(
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
        provider_id: str | None = Query(default=None),
        include_deleted: bool = Query(default=False),
        q: str | None = Query(default=None),
    ) -> dict[str, Any]:
        stmt = select(LLMModel)
        if provider_id:
            stmt = stmt.where(LLMModel.provider_id == _uuid_or_404(provider_id, "Provider"))
        if not include_deleted:
            stmt = stmt.where(LLMModel.delete_state.notin_(["soft_deleted", "purged"]))
        if q:
            stmt = stmt.where(
                or_(LLMModel.name.ilike(f"%{q}%"), LLMModel.model_id.ilike(f"%{q}%"))
            )
        rows = list((await session.execute(stmt.order_by(LLMModel.created_at.asc()))).scalars().all())
        return {"items": [model_to_dict(row) for row in rows], "total": len(rows)}

    @router.post("/models", status_code=201)
    async def create_model(
        body: ModelCreate,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        existing = (
            await session.execute(select(LLMModel).where(LLMModel.key == body.key))
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail={"error": {"code": "MODEL_KEY_CONFLICT", "message": "Model key 已存在"}})
        provider = await session.get(LLMProvider, _uuid_or_404(body.provider_id, "Provider"))
        if provider is None:
            raise HTTPException(status_code=404, detail="Provider 不存在")
        if provider.delete_state in ("soft_deleted", "purged"):
            raise HTTPException(status_code=409, detail="已删除的 Provider 不可引用")
        row = LLMModel(
            key=body.key,
            provider_id=provider.id,
            name=body.name,
            model_id=body.model_id,
            capabilities=_normalize_capabilities(body.capabilities),
            default_params=dict(body.default_params or {}),
            delete_state="active",
            enabled=body.enabled,
            created_by=_actor_of(user),
        )
        session.add(row)
        await session.flush()
        pricing_payloads: list[dict[str, Any]] = []
        if body.pricing:
            pricing_payloads.append(body.pricing)
        if body.pricing_snapshots:
            pricing_payloads.extend(body.pricing_snapshots)
        for payload in pricing_payloads:
            await _create_pricing_snapshot(session, row.id, payload)
        await write_audit(
            session,
            actor=_actor_of(user),
            action="llm_model.create",
            target_type="llm_model",
            target_id=str(row.id),
            detail={"key": row.key, "model_id": row.model_id, "provider_id": str(row.provider_id)},
        )
        await session.commit()
        data = model_to_dict(row)
        data["pricing_snapshots"] = [
            pricing_to_dict(p)
            for p in (
                await session.execute(
                    select(LLMPricingSnapshot)
                    .where(LLMPricingSnapshot.model_id == row.id)
                    .order_by(LLMPricingSnapshot.effective_from.asc())
                )
            ).scalars().all()
        ]
        return data

    @router.get("/models/{model_id}")
    async def get_model(
        model_id: str,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        row = await session.get(LLMModel, _uuid_or_404(model_id, "Model"))
        if row is None:
            raise HTTPException(status_code=404, detail="Model 不存在")
        data = model_to_dict(row)
        pricing_rows = (
            await session.execute(
                select(LLMPricingSnapshot)
                .where(LLMPricingSnapshot.model_id == row.id)
                .order_by(LLMPricingSnapshot.effective_from.asc())
            )
        ).scalars().all()
        data["pricing_snapshots"] = [pricing_to_dict(p) for p in pricing_rows]
        return data

    @router.put("/models/{model_id}")
    async def update_model(
        model_id: str,
        body: ModelUpdate,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        row = await session.get(LLMModel, _uuid_or_404(model_id, "Model"))
        if row is None:
            raise HTTPException(status_code=404, detail="Model 不存在")
        if row.delete_state in ("soft_deleted", "purged"):
            raise HTTPException(status_code=409, detail="已删除的 Model 不可修改")
        if body.provider_id is not None:
            provider = await session.get(LLMProvider, _uuid_or_404(body.provider_id, "Provider"))
            if provider is None:
                raise HTTPException(status_code=404, detail="Provider 不存在")
            if provider.delete_state in ("soft_deleted", "purged"):
                raise HTTPException(status_code=409, detail="已删除的 Provider 不可引用")
            row.provider_id = provider.id
        if body.name is not None:
            row.name = body.name
        if body.model_id is not None:
            row.model_id = body.model_id
        if body.capabilities is not None:
            row.capabilities = _normalize_capabilities(body.capabilities)
        if body.default_params is not None:
            row.default_params = dict(body.default_params)
        if body.enabled is not None:
            row.enabled = bool(body.enabled)
            if row.enabled and row.delete_state == "disabled":
                row.delete_state = "active"
            elif not row.enabled and row.delete_state == "active":
                row.delete_state = "disabled"
        pricing_payloads: list[dict[str, Any]] = []
        if body.pricing:
            pricing_payloads.append(body.pricing)
        if body.pricing_snapshots:
            pricing_payloads.extend(body.pricing_snapshots)
        created_pricing: list[LLMPricingSnapshot] = []
        for payload in pricing_payloads:
            created_pricing.append(await _create_pricing_snapshot(session, row.id, payload))
        row.updated_at = _now()
        await write_audit(
            session,
            actor=_actor_of(user),
            action="llm_model.update",
            target_type="llm_model",
            target_id=str(row.id),
            detail={"key": row.key, "model_id": row.model_id, "enabled": row.enabled},
        )
        await session.commit()
        data = model_to_dict(row)
        if created_pricing:
            data["pricing_snapshots"] = [pricing_to_dict(p) for p in created_pricing]
        return data

    @router.post("/models/{model_id}/enable")
    async def enable_model(
        model_id: str, session: AsyncSession = DBSession, user: dict = AdminUser
    ) -> dict[str, Any]:
        row = await session.get(LLMModel, _uuid_or_404(model_id, "Model"))
        if row is None:
            raise HTTPException(status_code=404, detail="Model 不存在")
        if row.delete_state in ("soft_deleted", "purged"):
            raise HTTPException(status_code=409, detail="已删除的 Model 不可启用")
        row.enabled = True
        row.delete_state = "active"
        row.updated_at = _now()
        await write_audit(session, actor=_actor_of(user), action="llm_model.enable", target_type="llm_model", target_id=str(row.id))
        await session.commit()
        return model_to_dict(row)

    @router.post("/models/{model_id}/disable")
    async def disable_model(
        model_id: str, session: AsyncSession = DBSession, user: dict = AdminUser
    ) -> dict[str, Any]:
        row = await session.get(LLMModel, _uuid_or_404(model_id, "Model"))
        if row is None:
            raise HTTPException(status_code=404, detail="Model 不存在")
        row.enabled = False
        if row.delete_state == "active":
            row.delete_state = "disabled"
        row.updated_at = _now()
        await write_audit(session, actor=_actor_of(user), action="llm_model.disable", target_type="llm_model", target_id=str(row.id))
        await session.commit()
        return model_to_dict(row)

    @router.delete("/models/{model_id}")
    async def delete_model(
        model_id: str,
        purge: bool = Query(default=False),
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        row = await session.get(LLMModel, _uuid_or_404(model_id, "Model"))
        if row is None:
            raise HTTPException(status_code=404, detail="Model 不存在")
        if purge:
            call_ref = (
                await session.execute(
                    select(func.count()).select_from(LLMCallRecord).where(LLMCallRecord.model_id == row.id)
                )
            ).scalar_one()
            profile_ref = (
                await session.execute(
                    select(func.count())
                    .select_from(AgentProfile)
                    .where(
                        or_(
                            AgentProfile.primary_model_id == row.id,
                            AgentProfile.fallback_model_id == row.id,
                        )
                    )
                )
            ).scalar_one()
            if call_ref or profile_ref:
                raise HTTPException(
                    status_code=409,
                    detail={"error": {"code": "MODEL_IN_USE", "message": "Model 存在历史执行引用或 Profile 引用，禁止物理删除"}},
                )
            await write_audit(session, actor=_actor_of(user), action="llm_model.purge", target_type="llm_model", target_id=str(row.id))
            await session.delete(row)
            await session.commit()
            return {"id": model_id, "purged": True}
        row.delete_state = "soft_deleted"
        row.enabled = False
        row.updated_at = _now()
        await write_audit(session, actor=_actor_of(user), action="llm_model.delete", target_type="llm_model", target_id=str(row.id))
        await session.commit()
        return model_to_dict(row)

    @router.post("/models/{model_id}/capability-test")
    async def capability_test_model(
        model_id: str,
        body: dict[str, Any] | None = None,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        row = await session.get(LLMModel, _uuid_or_404(model_id, "Model"))
        if row is None:
            raise HTTPException(status_code=404, detail="Model 不存在")
        if row.delete_state in ("soft_deleted", "purged"):
            raise HTTPException(status_code=409, detail="已删除的 Model 不可测试")
        if not row.enabled:
            raise HTTPException(status_code=409, detail="已停用的 Model 不可测试")
        provider = await session.get(LLMProvider, row.provider_id)
        if provider is None:
            raise HTTPException(status_code=404, detail="Provider 不存在")
        provider_cfg = _decrypt_provider_row(provider)
        model_cfg = {
            "id": str(row.id),
            "key": row.key,
            "model_id": row.model_id,
            "capabilities": dict(row.capabilities or {}),
            "default_params": dict(row.default_params or {}),
        }
        result = await run_test_call(
            session,
            task_type="capability_test",
            provider_cfg=provider_cfg,
            model_cfg=model_cfg,
            user=user,
        )
        result["model"] = model_to_dict(row)
        return result

    # ── Pricing ───────────────────────────────────────────────────────

    @router.get("/models/{model_id}/pricing")
    async def list_model_pricing(
        model_id: str,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        model_uuid = _uuid_or_404(model_id, "Model")
        row = await session.get(LLMModel, model_uuid)
        if row is None:
            raise HTTPException(status_code=404, detail="Model 不存在")
        snapshots = (
            await session.execute(
                select(LLMPricingSnapshot)
                .where(LLMPricingSnapshot.model_id == model_uuid)
                .order_by(LLMPricingSnapshot.effective_from.asc())
            )
        ).scalars().all()
        return {"items": [pricing_to_dict(p) for p in snapshots], "total": len(snapshots)}

    @router.post("/models/{model_id}/pricing", status_code=201)
    @router.post("/models/{model_id}/pricing-snapshots", status_code=201)
    async def create_model_pricing(
        model_id: str,
        body: PricingSnapshotCreate,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        model_uuid = _uuid_or_404(model_id, "Model")
        row = await session.get(LLMModel, model_uuid)
        if row is None:
            raise HTTPException(status_code=404, detail="Model 不存在")
        snapshot = await _create_pricing_snapshot(session, model_uuid, body.model_dump())
        await write_audit(
            session,
            actor=_actor_of(user),
            action="llm_pricing.create",
            target_type="llm_pricing_snapshot",
            target_id=str(snapshot.id),
            detail={"model_id": str(model_uuid), "currency": snapshot.currency, "is_free": snapshot.is_free},
        )
        await session.commit()
        return pricing_to_dict(snapshot)

    # ── Tools manifest ────────────────────────────────────────────────

    @router.get("/tools")
    async def list_tools_manifest(user: dict = AdminUser) -> dict[str, Any]:
        tools = list(load_tool_manifest().values())
        return {"items": tools, "total": len(tools)}

    # ── Agent / Profile 错误映射 ──────────────────────────────────────

    def _agent_error(exc: Exception) -> HTTPException:
        if isinstance(exc, InvalidOverrideError):
            return HTTPException(
                status_code=400,
                detail={"error": {"code": "invalid_override", "message": str(exc)}},
            )
        if isinstance(exc, UnknownToolError):
            return HTTPException(
                status_code=400,
                detail={
                    "error": {
                        "code": "INVALID_TOOL",
                        "message": f"工具白名单包含内部注册表不存在的工具: {', '.join(exc.unknown)}",
                        "unknown_tools": exc.unknown,
                    }
                },
            )
        if isinstance(exc, (agent_service.AgentKeyConflictError, agent_service.ProfileKeyConflictError)):
            return HTTPException(
                status_code=409,
                detail={"error": {"code": "KEY_CONFLICT", "message": str(exc)}},
            )
        if isinstance(
            exc,
            (agent_service.AgentKeyImmutableError, agent_service.ProfileKeyImmutableError),
        ):
            return HTTPException(
                status_code=409,
                detail={"error": {"code": "KEY_IMMUTABLE", "message": str(exc)}},
            )
        if isinstance(exc, agent_service.ModelReferenceError):
            return HTTPException(
                status_code=400,
                detail={"error": {"code": "MODEL_REFERENCE_INVALID", "message": str(exc)}},
            )
        if isinstance(exc, agent_service.ProfileInUseError):
            return HTTPException(
                status_code=409,
                detail={"error": {"code": "PROFILE_IN_USE", "message": str(exc)}},
            )
        if isinstance(exc, agent_service.VersionNotFoundError):
            return HTTPException(
                status_code=404,
                detail={"error": {"code": "VERSION_NOT_FOUND", "message": str(exc)}},
            )
        if isinstance(exc, agent_service.AgentNotFoundError):
            return HTTPException(status_code=404, detail={"error": {"code": "NOT_FOUND", "message": str(exc)}})
        return HTTPException(status_code=400, detail={"error": {"code": "INVALID_REQUEST", "message": str(exc)}})

    def _mask_sensitive(value: Any) -> Any:
        sensitive = ("api_key", "secret", "password", "token", "authorization", "credential", "headers")
        if isinstance(value, dict):
            return {
                str(k): ("***" if any(s in str(k).lower() for s in sensitive) else _mask_sensitive(v))
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [_mask_sensitive(v) for v in value]
        if isinstance(value, str):
            import re

            return re.sub(r"(sk-|tp-)[A-Za-z0-9_\-]+", "***", value)
        return value

    async def _preview_agent(
        session: AsyncSession,
        agent_row: Agent,
        *,
        mode: str = "config",
        source: str = "sample",
        session_id: str | None = None,
        pasted_text: str | None = None,
        run_type: str = "FULL_ANALYSIS",
    ) -> dict[str, Any]:
        if mode == "assembled":
            from reqradar.cognitive_rt.artifacts import template_registry
            from reqradar.cognitive_rt.harness.budgets import resolve_budget
            from reqradar.cognitive_rt.harness.tools import manifest_for_tools, resolve_effective_tools
            from reqradar.cognitive_rt.prompts.assembler import PromptAssembler

            task_role = agent_row.role or "primary_analysis"
            try:
                effective_tools = resolve_effective_tools(
                    task_role=task_role, run_type=run_type,
                    agent_tools=list(agent_row.tools or []), strict_primary=False,
                )
            except Exception:  # noqa: BLE001
                effective_tools = []
            dynamic_context: dict[str, Any]
            if source == "session" and session_id:
                from reqradar.kernel.models import CognitiveSession

                try:
                    sid = UUID(str(session_id))
                except (ValueError, TypeError) as exc:
                    raise HTTPException(status_code=400, detail={"error": {"code": "INVALID_SESSION", "message": "session_id 非法"}}) from exc
                srow = await session.get(CognitiveSession, sid)
                if srow is None:
                    raise HTTPException(status_code=404, detail={"error": {"code": "NOT_FOUND", "message": "Session 不存在"}})
                snap = dict((srow.config or {}).get("input_snapshot") or {})
                dynamic_context = {
                    "source": "session",
                    "session_id": str(srow.session_id),
                    "session_status": srow.status,
                    "run_type": run_type,
                    "input_snapshot": _mask_sensitive(snap),
                }
            elif source == "paste":
                dynamic_context = {
                    "source": "paste",
                    "run_type": run_type,
                    "external_context": {"pasted_requirement": _mask_sensitive(str(pasted_text or "")[:4000])},
                }
            else:
                dynamic_context = {
                    "source": "sample",
                    "run_type": run_type,
                    "sample_context": _mask_sensitive({
                        "requirement_text": "示例需求（脱敏沙盒）",
                        "analysis_focus": "示例分析重点",
                        "api_key": "sk-sample-secret",
                    }),
                }
            template = template_registry.resolve_template_for_run(run_type, {})
            assembled = PromptAssembler().assemble(
                task_role=task_role,
                agent_config={
                    "system_prompt": agent_row.system_prompt,
                    "context_config": dict(agent_row.context_config or {}),
                    "tools": list(agent_row.tools or []),
                },
                effective_tools=effective_tools,
                tool_manifest=manifest_for_tools(effective_tools),
                template=template,
                dynamic_context=dynamic_context,
                token_budget=int(resolve_budget(run_type, run_params=agent_row.run_params or {}).get("token_budget", 8000)),
            )
            return {
                "mode": "assembled",
                "source": source,
                "task_role": task_role,
                "model_role": agent_row.model_role,
                "system": assembled.system,
                "messages": assembled.messages,
                "prompt_hash": assembled.prompt_hash,
                "assembler_version": assembled.assembler_version,
                "token_estimate": assembled.token_estimate,
                "effective_tools": assembled.effective_tools,
                "effective_budget": resolve_budget(run_type, run_params=agent_row.run_params or {}),
                "template": {"template_key": template["template_key"], "template_version": template["template_version"]},
                "redacted": True,
                "side_effects": False,
            }
        profile_row = (
            await session.get(AgentProfile, agent_row.profile_id)
            if agent_row.profile_id
            else None
        )
        model_row = (
            await session.get(LLMModel, profile_row.primary_model_id)
            if profile_row is not None and profile_row.primary_model_id
            else None
        )
        provider_row = (
            await session.get(LLMProvider, model_row.provider_id) if model_row is not None else None
        )
        try:
            resolved = resolve_config(
                env=os.environ,
                provider={
                    key: value
                    for key, value in (
                        ("protocol", provider_row.protocol if provider_row else None),
                        ("base_url", provider_row.base_url if provider_row else None),
                        ("credentials", "***" if provider_row and provider_row.credentials_encrypted else None),
                    )
                    if value is not None
                },
                model={
                    "model_id": model_row.model_id if model_row else None,
                    "capabilities": dict(model_row.capabilities or {}) if model_row else {},
                    "default_params": dict(model_row.default_params or {}) if model_row else {},
                },
                profile={
                    "params": dict(profile_row.params or {}) if profile_row else {},
                    "budget": dict(profile_row.budget or {}) if profile_row else {},
                    "timeout_ms": profile_row.timeout_ms if profile_row else None,
                    "retry_policy": dict(profile_row.retry_policy or {}) if profile_row else {},
                },
                agent={
                    "system_prompt": agent_row.system_prompt,
                    "tools": list(agent_row.tools or []),
                    "tools_mode": agent_row.tools_mode,
                    "run_params": dict(agent_row.run_params or {}),
                    "context_config": dict(agent_row.context_config or {}),
                    "output_constraints": dict(agent_row.output_constraints or {}),
                    "allowed_override_fields": list(agent_row.allowed_override_fields or []),
                },
            )
            effective = dict(resolved.effective_params)
            effective["provider_base_url"] = provider_row.base_url if provider_row else None
            effective["provider_id"] = str(provider_row.id) if provider_row else None
            effective["model_name"] = model_row.model_id if model_row else None
            if effective.get("system_prompt") is not None:
                effective["system_prompt"] = "[agent]"
            return {
                "mode": "config",
                "mode_label": "配置解析预览",
                "effective_params": effective,
                "tools": resolved.tools,
                "model_role": agent_row.model_role,
                "task_role": agent_row.role,
                "config_resolution_trace": resolved.config_resolution_trace,
            }
        except InvalidOverrideError as exc:
            raise _agent_error(exc) from exc

    # ── Profile 管理 ──────────────────────────────────────────────────

    @router.get("/profiles")
    async def list_profiles(
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
        q: str | None = Query(default=None),
        enabled: bool | None = Query(default=None),
        include_deleted: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        stmt = select(AgentProfile)
        if not include_deleted:
            stmt = stmt.where(AgentProfile.deleted_at.is_(None))
        if enabled is not None:
            stmt = stmt.where(AgentProfile.enabled == enabled)
        if q:
            stmt = stmt.where(
                or_(AgentProfile.name.ilike(f"%{q}%"), AgentProfile.key.ilike(f"%{q}%"))
            )
        total = int(
            (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
        )
        rows = (
            await session.execute(
                stmt.order_by(AgentProfile.created_at.asc()).limit(limit).offset(offset)
            )
        ).scalars().all()
        return {
            "items": [agent_service.profile_to_dict(r) for r in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @router.post("/profiles", status_code=201)
    async def create_profile(
        body: ProfileCreate,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        try:
            row = await agent_service.create_profile(
                session, body.model_dump(), actor=_actor_of(user)
            )
        except Exception as exc:  # noqa: BLE001
            await session.rollback()
            raise _agent_error(exc) from exc
        await session.commit()
        return agent_service.profile_to_dict(row)

    @router.get("/profiles/{profile_id}")
    async def get_profile(
        profile_id: str,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        row = await session.get(AgentProfile, _uuid_or_404(profile_id, "Profile"))
        if row is None:
            raise HTTPException(status_code=404, detail={"error": {"code": "NOT_FOUND", "message": "Profile 不存在"}})
        return agent_service.profile_to_dict(row)

    @router.put("/profiles/{profile_id}")
    async def update_profile(
        profile_id: str,
        body: ProfileUpdate,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        data = body.model_dump(exclude_unset=True)
        try:
            row = await agent_service.update_profile(
                session,
                profile_id,
                data,
                actor=_actor_of(user),
                change_summary=body.change_summary,
            )
        except Exception as exc:  # noqa: BLE001
            await session.rollback()
            raise _agent_error(exc) from exc
        await session.commit()
        return agent_service.profile_to_dict(row)

    @router.get("/profiles/{profile_id}/versions")
    async def list_profile_versions(
        profile_id: str,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        profile_uuid = _uuid_or_404(profile_id, "Profile")
        row = await session.get(AgentProfile, profile_uuid)
        versions = await agent_service.list_config_versions(
            session,
            target_type="agent_profile",
            target_id=profile_uuid,
            target_key=row.key if row else None,
        )
        return {
            "items": [agent_service.config_version_to_dict(v) for v in versions],
            "total": len(versions),
        }

    @router.post("/profiles/{profile_id}/rollback")
    async def rollback_profile(
        profile_id: str,
        body: RollbackRequest,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        try:
            row = await agent_service.rollback_profile(
                session, profile_id, body.version, actor=_actor_of(user)
            )
        except Exception as exc:  # noqa: BLE001
            await session.rollback()
            raise _agent_error(exc) from exc
        await session.commit()
        return agent_service.profile_to_dict(row)

    @router.delete("/profiles/{profile_id}")
    async def delete_profile(
        profile_id: str,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        try:
            row = await agent_service.soft_delete_profile(
                session, profile_id, actor=_actor_of(user)
            )
        except Exception as exc:  # noqa: BLE001
            await session.rollback()
            raise _agent_error(exc) from exc
        await session.commit()
        return agent_service.profile_to_dict(row)

    # ── Agent 管理 ────────────────────────────────────────────────────

    @router.get("/agents")
    async def list_agents(
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
        q: str | None = Query(default=None),
        enabled: bool | None = Query(default=None),
        include_deleted: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        stmt = select(Agent)
        if not include_deleted:
            stmt = stmt.where(Agent.deleted_at.is_(None))
        if enabled is not None:
            stmt = stmt.where(Agent.enabled == enabled)
        if q:
            stmt = stmt.where(or_(Agent.name.ilike(f"%{q}%"), Agent.key.ilike(f"%{q}%")))
        total = int(
            (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
        )
        rows = (
            await session.execute(stmt.order_by(Agent.created_at.asc()).limit(limit).offset(offset))
        ).scalars().all()
        return {
            "items": [agent_service.agent_to_dict(r) for r in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @router.post("/agents", status_code=201)
    async def create_agent(
        body: AgentCreate,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        try:
            row = await agent_service.create_agent(
                session, body.model_dump(), actor=_actor_of(user)
            )
        except Exception as exc:  # noqa: BLE001
            await session.rollback()
            raise _agent_error(exc) from exc
        await session.commit()
        return agent_service.agent_to_dict(row)

    @router.get("/agents/{agent_id}")
    async def get_agent(
        agent_id: str,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        row = await session.get(Agent, _uuid_or_404(agent_id, "Agent"))
        if row is None:
            raise HTTPException(status_code=404, detail={"error": {"code": "NOT_FOUND", "message": "Agent 不存在"}})
        return agent_service.agent_to_dict(row)

    @router.put("/agents/{agent_id}")
    async def update_agent(
        agent_id: str,
        body: AgentUpdate,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        data = body.model_dump(exclude_unset=True)
        try:
            row = await agent_service.update_agent(
                session,
                agent_id,
                data,
                actor=_actor_of(user),
                change_summary=body.change_summary,
            )
        except Exception as exc:  # noqa: BLE001
            await session.rollback()
            raise _agent_error(exc) from exc
        await session.commit()
        return agent_service.agent_to_dict(row)

    @router.get("/agents/{agent_id}/versions")
    async def list_agent_versions(
        agent_id: str,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        agent_uuid = _uuid_or_404(agent_id, "Agent")
        row = await session.get(Agent, agent_uuid)
        versions = await agent_service.list_config_versions(
            session,
            target_type="agent",
            target_id=agent_uuid,
            target_key=row.key if row else None,
        )
        return {
            "items": [agent_service.config_version_to_dict(v) for v in versions],
            "total": len(versions),
        }

    @router.get("/agents/by-key/{agent_key}/versions")
    async def list_agent_versions_by_key(
        agent_key: str,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        versions = await agent_service.get_agent_versions_by_key(session, agent_key)
        return {
            "items": [agent_service.config_version_to_dict(v) for v in versions],
            "total": len(versions),
        }

    @router.post("/agents/{agent_id}/rollback")
    async def rollback_agent(
        agent_id: str,
        body: RollbackRequest,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        try:
            row = await agent_service.rollback_agent(
                session, agent_id, body.version, actor=_actor_of(user)
            )
        except Exception as exc:  # noqa: BLE001
            await session.rollback()
            raise _agent_error(exc) from exc
        await session.commit()
        return agent_service.agent_to_dict(row)

    @router.delete("/agents/{agent_id}")
    async def delete_agent(
        agent_id: str,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        try:
            row = await agent_service.soft_delete_agent(
                session, agent_id, actor=_actor_of(user)
            )
        except Exception as exc:  # noqa: BLE001
            await session.rollback()
            raise _agent_error(exc) from exc
        await session.commit()
        return agent_service.agent_to_dict(row)

    @router.get("/agents/{agent_id}/preview")
    async def preview_agent(
        agent_id: str,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
        mode: str = Query(default="config", pattern="^(config|assembled)$"),
        source: str = Query(default="sample", pattern="^(sample|session|paste)$"),
        session_id: str | None = Query(default=None),
        pasted_text: str | None = Query(default=None),
        run_type: str = Query(default="FULL_ANALYSIS"),
    ) -> dict[str, Any]:
        row = await session.get(Agent, _uuid_or_404(agent_id, "Agent"))
        if row is None:
            raise HTTPException(status_code=404, detail={"error": {"code": "NOT_FOUND", "message": "Agent 不存在"}})
        return await _preview_agent(
            session, row, mode=mode, source=source, session_id=session_id,
            pasted_text=pasted_text, run_type=run_type,
        )

    # ── P4 观测查询 / 成本聚合 / CSV 导出 ─────────────────────────────

    def _call_clauses(
        *,
        agent_key: str | None,
        model: str | None,
        project_id: str | None,
        task_type: str | None,
        status: str | None,
        start_time: str | None,
        end_time: str | None,
        run_id: str | None = None,
        session_id: str | None = None,
    ) -> list[Any]:
        project_uuid, start, end = _validate_common_filters(
            task_type=task_type,
            project_id=project_id,
            start_time=start_time,
            end_time=end_time,
        )
        run_uuid = _parse_query_uuid(run_id, "run_id")
        session_uuid = _parse_query_uuid(session_id, "session_id")
        return _call_query_filters(
            project_uuid=project_uuid,
            agent_key=agent_key,
            model=model,
            task_type=task_type,
            status=status,
            start=start,
            end=end,
            run_id=run_uuid,
            session_id=session_uuid,
        )

    @router.get("/calls")
    @router.get("/observability/calls")
    async def query_calls(
        agent_key: str | None = Query(default=None),
        model: str | None = Query(default=None),
        project_id: str | None = Query(default=None),
        task_type: str | None = Query(default=None),
        status: str | None = Query(default=None),
        start_time: str | None = Query(default=None),
        end_time: str | None = Query(default=None),
        from_time: str | None = Query(default=None),
        to_time: str | None = Query(default=None),
        run_id: str | None = Query(default=None),
        session_id: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        clauses = _call_clauses(
            agent_key=agent_key,
            model=model,
            project_id=project_id,
            task_type=task_type,
            status=status,
            start_time=start_time or from_time,
            end_time=end_time or to_time,
            run_id=run_id,
            session_id=session_id,
        )
        total = await _count_calls(session, clauses)
        rows = await _query_calls(session, clauses, limit=limit, offset=offset)
        items = await _attach_snapshot_refs(session, rows)
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    @router.get("/calls/export")
    @router.get("/observability/calls/export")
    async def export_calls_csv(
        agent_key: str | None = Query(default=None),
        model: str | None = Query(default=None),
        project_id: str | None = Query(default=None),
        task_type: str | None = Query(default=None),
        status: str | None = Query(default=None),
        start_time: str | None = Query(default=None),
        end_time: str | None = Query(default=None),
        from_time: str | None = Query(default=None),
        to_time: str | None = Query(default=None),
        run_id: str | None = Query(default=None),
        session_id: str | None = Query(default=None),
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> Response:
        clauses = _call_clauses(
            agent_key=agent_key,
            model=model,
            project_id=project_id,
            task_type=task_type,
            status=status,
            start_time=start_time or from_time,
            end_time=end_time or to_time,
            run_id=run_id,
            session_id=session_id,
        )
        rows = await _query_calls(session, clauses)
        await write_audit(
            session,
            actor=_actor_of(user),
            action="llm_calls.export",
            target_type="llm_call_record",
            target_id=None,
            detail={
                "count": len(rows),
                "filters": {
                    "agent_key": agent_key,
                    "model": model,
                    "project_id": project_id,
                    "task_type": task_type,
                    "status": status,
                },
            },
        )
        await session.commit()
        return _csv_response(
            "llm-call-records.csv",
            CALL_EXPORT_HEADER,
            [_call_export_row(row) for row in rows],
        )

    @router.get("/cost/summary")
    @router.get("/costs")
    @router.get("/observability/costs")
    async def cost_summary(
        agent_key: str | None = Query(default=None),
        model: str | None = Query(default=None),
        project_id: str | None = Query(default=None),
        task_type: str | None = Query(default=None),
        status: str | None = Query(default=None),
        start_time: str | None = Query(default=None),
        end_time: str | None = Query(default=None),
        from_time: str | None = Query(default=None),
        to_time: str | None = Query(default=None),
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        clauses = _call_clauses(
            agent_key=agent_key,
            model=model,
            project_id=project_id,
            task_type=task_type,
            status=status,
            start_time=start_time or from_time,
            end_time=end_time or to_time,
        )
        def _new_stats() -> dict[str, Any]:
            return {
                "call_count": 0,
                "retry_count": 0,
                "fallback_count": 0,
                "usage": {},
                "buckets": {},
                "unpriced": 0,
            }

        def _accumulate(stats: dict[str, Any], row: Any) -> None:
            stats["call_count"] += 1
            if row.retry_of_call_id is not None or int(row.attempt_index or 0) > 0:
                stats["retry_count"] += 1
            if row.fallback_used:
                stats["fallback_count"] += 1
            stats["usage"] = merge_usage(stats["usage"], row.usage or {})
            if row.total_cost is None or not row.currency:
                stats["unpriced"] += 1
                return
            bucket = stats["buckets"].setdefault(
                row.currency, {"estimated": 0.0, "provider_reported": 0.0}
            )
            source = "provider_reported" if row.cost_source == "provider_reported" else "estimated"
            bucket[source] = round(bucket[source] + float(row.total_cost or 0.0), 10)

        def _payload(stats: dict[str, Any]) -> dict[str, Any]:
            cost_total: dict[str, Any] = {}
            for currency in sorted(stats["buckets"]):
                bucket = stats["buckets"][currency]
                cost_total[currency] = {
                    "estimated": round(bucket["estimated"], 10),
                    "provider_reported": round(bucket["provider_reported"], 10),
                }
            cost_total["unpriced_call_count"] = stats["unpriced"]
            return {
                "call_count": stats["call_count"],
                "retry_count": stats["retry_count"],
                "fallback_count": stats["fallback_count"],
                "usage": stats["usage"],
                "cost_total": cost_total,
            }

        stmt = (
            select(
                LLMCallRecord.currency,
                LLMCallRecord.cost_source,
                LLMCallRecord.total_cost,
                LLMCallRecord.usage,
                LLMCallRecord.agent_key,
                LLMCallRecord.task_type,
                LLMCallRecord.retry_of_call_id,
                LLMCallRecord.attempt_index,
                LLMCallRecord.fallback_used,
                AnalysisRunRecord.project_id,
                AnalysisRunRecord.agent_key.label("run_agent_key"),
            )
            .join(AnalysisRunRecord, LLMCallRecord.run_id == AnalysisRunRecord.run_id)
            .where(*clauses)
        )
        overall = _new_stats()
        by_project_stats: dict[str, dict[str, Any]] = {}
        by_agent_stats: dict[tuple[str, str], dict[str, Any]] = {}
        stream = await session.stream(stmt)
        try:
            async for row in stream:
                _accumulate(overall, row)
                project_key = str(row.project_id) if row.project_id else "none"
                _accumulate(by_project_stats.setdefault(project_key, _new_stats()), row)
                raw_agent = row.agent_key or row.run_agent_key
                if raw_agent:
                    agent_group = ("agent", str(raw_agent))
                elif row.task_type in ("capability_test", "connection_test"):
                    agent_group = ("system_test", "")
                else:
                    agent_group = ("unattributed", "")
                _accumulate(by_agent_stats.setdefault(agent_group, _new_stats()), row)
        finally:
            await stream.close()

        aggregate = _payload(overall)
        buckets = {
            key: value
            for key, value in aggregate["cost_total"].items()
            if key != "unpriced_call_count"
        }
        by_project = []
        for project_key, stats in sorted(by_project_stats.items()):
            payload = _payload(stats)
            by_project.append(
                {
                    "project_id": None if project_key == "none" else project_key,
                    "call_count": payload["call_count"],
                    "usage": payload["usage"],
                    "cost_total": payload["cost_total"],
                }
            )
        by_agent = []
        for (scope, agent_value), stats in sorted(by_agent_stats.items()):
            payload = _payload(stats)
            by_agent.append(
                {
                    "agent_key": agent_value if scope == "agent" else None,
                    "scope": scope,
                    "call_count": payload["call_count"],
                    "usage": payload["usage"],
                    "cost_total": payload["cost_total"],
                }
            )
        by_currency = [
            {"currency": currency, **bucket} for currency, bucket in sorted(buckets.items())
        ]
        return {
            "call_count": aggregate["call_count"],
            "retry_count": aggregate["retry_count"],
            "fallback_count": aggregate["fallback_count"],
            "unpriced_call_count": overall["unpriced"],
            "usage": aggregate["usage"],
            "cost_total": aggregate["cost_total"],
            "buckets": buckets,
            "by_currency": by_currency,
            "by_project": by_project,
            "by_agent": by_agent,
        }

    @router.get("/runs")
    async def query_runs(
        agent_key: str | None = Query(default=None),
        project_id: str | None = Query(default=None),
        task_type: str | None = Query(default=None),
        status: str | None = Query(default=None),
        start_time: str | None = Query(default=None),
        end_time: str | None = Query(default=None),
        from_time: str | None = Query(default=None),
        to_time: str | None = Query(default=None),
        session_id: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        project_uuid, start, end = _validate_common_filters(
            task_type=task_type,
            project_id=project_id,
            start_time=start_time or from_time,
            end_time=end_time or to_time,
        )
        session_uuid = _parse_query_uuid(session_id, "session_id")
        clauses: list[Any] = []
        if project_uuid is not None:
            clauses.append(AnalysisRunRecord.project_id == project_uuid)
        if agent_key:
            clauses.append(AnalysisRunRecord.agent_key == agent_key)
        if task_type:
            clauses.append(AnalysisRunRecord.task_type == task_type)
        if status:
            if status not in _RUN_STATUSES:
                raise HTTPException(
                    status_code=400,
                    detail={"error": {"code": "INVALID_FILTER", "message": f"非法 run status: {status}"}},
                )
            clauses.append(AnalysisRunRecord.status == status)
        if start is not None:
            clauses.append(AnalysisRunRecord.created_at >= start)
        if end is not None:
            clauses.append(AnalysisRunRecord.created_at <= end)
        if session_uuid is not None:
            clauses.append(AnalysisRunRecord.session_id == session_uuid)
        total = int(
            (
                await session.execute(
                    select(func.count()).select_from(AnalysisRunRecord).where(*clauses)
                )
            ).scalar_one()
        )
        rows = list(
            (
                await session.execute(
                    select(AnalysisRunRecord)
                    .where(*clauses)
                    .order_by(AnalysisRunRecord.created_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).scalars().all()
        )
        return {
            "items": [run_to_dict(row) for row in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @router.get("/runs/export")
    async def export_runs_csv(
        agent_key: str | None = Query(default=None),
        project_id: str | None = Query(default=None),
        task_type: str | None = Query(default=None),
        status: str | None = Query(default=None),
        start_time: str | None = Query(default=None),
        end_time: str | None = Query(default=None),
        from_time: str | None = Query(default=None),
        to_time: str | None = Query(default=None),
        session_id: str | None = Query(default=None),
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> Response:
        project_uuid, start, end = _validate_common_filters(
            task_type=task_type,
            project_id=project_id,
            start_time=start_time or from_time,
            end_time=end_time or to_time,
        )
        session_uuid = _parse_query_uuid(session_id, "session_id")
        clauses: list[Any] = []
        if project_uuid is not None:
            clauses.append(AnalysisRunRecord.project_id == project_uuid)
        if agent_key:
            clauses.append(AnalysisRunRecord.agent_key == agent_key)
        if task_type:
            clauses.append(AnalysisRunRecord.task_type == task_type)
        if status:
            if status not in _RUN_STATUSES:
                raise HTTPException(
                    status_code=400,
                    detail={"error": {"code": "INVALID_FILTER", "message": f"非法 run status: {status}"}},
                )
            clauses.append(AnalysisRunRecord.status == status)
        if start is not None:
            clauses.append(AnalysisRunRecord.created_at >= start)
        if end is not None:
            clauses.append(AnalysisRunRecord.created_at <= end)
        if session_uuid is not None:
            clauses.append(AnalysisRunRecord.session_id == session_uuid)
        rows = list(
            (
                await session.execute(
                    select(AnalysisRunRecord)
                    .where(*clauses)
                    .order_by(AnalysisRunRecord.created_at.desc())
                )
            ).scalars().all()
        )
        await write_audit(
            session,
            actor=_actor_of(user),
            action="llm_runs.export",
            target_type="analysis_run_record",
            target_id=None,
            detail={"count": len(rows), "filters": {"agent_key": agent_key, "project_id": project_id, "task_type": task_type, "status": status}},
        )
        await session.commit()
        return _csv_response(
            "analysis-run-records.csv",
            RUN_EXPORT_HEADER,
            [_run_export_row(row) for row in rows],
        )

    @router.get("/runs/{run_id}")
    async def get_run_detail(
        run_id: str,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        run_uuid = _parse_query_uuid(run_id, "run_id")
        run = await session.get(AnalysisRunRecord, run_uuid) if run_uuid else None
        if run is None:
            raise HTTPException(status_code=404, detail={"error": {"code": "NOT_FOUND", "message": "Run 不存在"}})
        calls = list(
            (
                await session.execute(
                    select(LLMCallRecord)
                    .where(LLMCallRecord.run_id == run.run_id)
                    .order_by(LLMCallRecord.created_at.asc(), LLMCallRecord.attempt_index.asc())
                )
            ).scalars().all()
        )
        call_items = await _attach_snapshot_refs(session, calls)
        run_snapshot = (
            await session.get(ExecutionSnapshot, run.run_snapshot_id)
            if run.run_snapshot_id
            else None
        )
        return {
            "run": run_to_dict(run),
            "calls": call_items,
            "snapshot_ref": snapshot_ref_to_dict(run_snapshot, run.run_snapshot_id),
            "association_chain": [
                {
                    "call_id": str(call.call_id),
                    "attempt_index": call.attempt_index,
                    "retry_of_call_id": str(call.retry_of_call_id) if call.retry_of_call_id else None,
                    "fallback_of_call_id": str(call.fallback_of_call_id) if call.fallback_of_call_id else None,
                    "requested_model_id": call.requested_model_id,
                    "actual_model_id": call.actual_model_id,
                    "fallback_used": call.fallback_used,
                    "fallback_reason": call.fallback_reason,
                    "status": call.status,
                    "error_type": call.error_type,
                }
                for call in calls
            ],
        }

    # ── Credential rotation ───────────────────────────────────────────

    @router.post("/credentials/rotate")
    async def rotate_credentials(
        body: CredentialRotateRequest | None = None,
        session: AsyncSession = DBSession,
        user: dict = AdminUser,
    ) -> dict[str, Any]:
        dry_run = bool(body and body.dry_run)
        rows = list((await session.execute(select(LLMProvider))).scalars().all())
        rotated = 0
        fields = ["credentials_encrypted", "headers_encrypted", "proxy_encrypted"]
        for row in rows:
            changed = False
            for field_name in fields:
                envelope = getattr(row, field_name)
                if not envelope:
                    continue
                try:
                    decrypted = decrypt_secret(envelope)
                    if not dry_run:
                        new_envelope = encrypt_secret(decrypted)
                        setattr(row, field_name, new_envelope)
                        changed = True
                except (CryptoError, MasterKeyError) as exc:
                    raise HTTPException(
                        status_code=400,
                        detail={"error": {"code": "LLM_MASTER_KEY_ERROR", "message": str(exc)}},
                    ) from exc
            if changed:
                rotated += 1
                row.updated_at = _now()
                await write_audit(
                    session,
                    actor=_actor_of(user),
                    action="llm_provider.credentials.rotate",
                    target_type="llm_provider",
                    target_id=str(row.id),
                    detail={"rotated": True},
                )
        if not dry_run:
            await session.commit()
        return {"rotated_providers": rotated, "dry_run": dry_run}

    return router
