"""统一 LLM Runtime：配置冻结、能力/预算校验、快照→调用→记录、重试与主备。"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.kernel.models import (
    Agent,
    AgentProfile,
    AnalysisRunRecord,
    LLMModel,
    LLMProvider,
)
from reqradar.llm import records
from reqradar.llm.adapters.base import AdapterConfig, BaseAdapter, get_adapter
from reqradar.llm.contracts import (
    AdapterMeta,
    CapabilityDeclaration,
    ExecutionContext,
    LLMError,
    LLMErrorType,
    ModelRequest,
    ModelResponse,
    Usage,
    allowed_reasoning_efforts,
    build_io_meta,
    compute_model_config_hash,
    thinking_effort_value,
)
from reqradar.llm.crypto import (
    CryptoError,
    MasterKeyError,
    decrypt_provider_material,
)
from reqradar.llm.pricing import CostEstimate, estimate_cost, select_pricing_snapshot
from reqradar.llm.resolver import (
    InvalidOverrideError,
    ResolvedConfig,
    resolve_config,
)

logger = logging.getLogger("reqradar.llm.runtime")

_OVERRIDEABLE_FIELDS = {
    "temperature",
    "top_p",
    "max_output_tokens",
    "thinking",
    "stop",
    "tools",
    "tools_mode",
    "response_format",
    "model_id",
}
_ALL_OVERRIDEABLE = list(_OVERRIDEABLE_FIELDS)


class RuntimeConfigError(LLMError):
    """DB 中的 LLM 配置不可用（停用/删除/凭据无法解密等）。"""

    def __init__(self, message: str) -> None:
        super().__init__(
            LLMErrorType.INVALID_REQUEST_ERROR,
            message,
            retryable=False,
            error_code="config_unavailable",
        )


class SnapshotWriteError(LLMError):
    """call 快照写入失败（fail-closed）。"""

    def __init__(self, message: str = "执行快照写入失败") -> None:
        super().__init__(
            LLMErrorType.PROVIDER_ERROR,
            message,
            retryable=False,
            error_code="snapshot_write_failed",
        )


@dataclass
class RuntimeInvocationResult:
    response: ModelResponse
    calls: list[Any] = field(default_factory=list)
    run_id: str | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.response, name)


@dataclass
class FrozenRun:
    run_id: str
    context: ExecutionContext
    resolved: ResolvedConfig
    resolve_inputs: dict[str, Any]
    provider: dict[str, Any]
    model: dict[str, Any]
    fallback_model: dict[str, Any] | None = None
    fallback_provider: dict[str, Any] | None = None
    run_snapshot_id: str | None = None
    requested_model_id: str = ""
    fallback_used: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


def _safe_uuid(value: Any) -> UUID | None:
    if value is None or value == "":
        return None
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _legacy_capabilities(env: dict[str, Any]) -> dict[str, Any]:
    reasoning = bool(str(env.get("LLM_REASONING_EFFORT", "")).strip())
    try:
        max_tokens = int(float(env.get("LLM_MAX_TOKENS", 8192)))
    except (TypeError, ValueError):
        max_tokens = 8192
    return {
        "input_modalities": ["text"],
        "output_modalities": ["text"],
        "structured_output_kind": "prompt_json",
        "supports_tool_calling": True,
        "thinking_kind": "reasoning_effort" if reasoning else "none",
        "requires_reasoning_content_passthrough": True,
        "max_tokens_includes_reasoning": True,
        "cache_kind": "none",
        "context_window": 128000,
        "max_output_tokens": max_tokens,
        "degrade_params": [],
        "provider_extensions": {},
    }


def _default_capabilities() -> dict[str, Any]:
    return CapabilityDeclaration().to_dict()


class LLMRuntime:
    """统一执行层入口。run 创建时冻结配置，调用时每次尝试写入快照与记录。"""

    def __init__(
        self,
        session: AsyncSession,
        *,
        env: dict[str, Any] | None = None,
        adapter: BaseAdapter | None = None,
        allowed_private_hosts: list[str] | None = None,
        sleep_fn=None,
    ) -> None:
        self.session = session
        self.env = dict(env) if env is not None else dict(os.environ)
        self.adapter = adapter
        self.allowed_private_hosts = allowed_private_hosts
        self._sleep = sleep_fn or asyncio.sleep
        self._runs: dict[str, FrozenRun] = {}
        self._last_record_ts: datetime | None = None

    def _next_record_ts(self) -> datetime:
        now = datetime.now(UTC)
        if self._last_record_ts is not None and now <= self._last_record_ts:
            now = self._last_record_ts + timedelta(microseconds=1)
        self._last_record_ts = now
        return now

    # ------------------------------------------------------------------
    # Run 创建与配置冻结
    # ------------------------------------------------------------------

    async def create_run(
        self,
        context: ExecutionContext,
        *,
        provider: dict[str, Any] | None = None,
        model: dict[str, Any] | None = None,
        profile: dict[str, Any] | None = None,
        agent: dict[str, Any] | None = None,
        fallback_model: dict[str, Any] | None = None,
        fallback_provider: dict[str, Any] | None = None,
        env: dict[str, Any] | None = None,
        request_overrides: dict[str, Any] | None = None,
        run_id: str | None = None,
        commit: bool = True,
    ) -> FrozenRun:
        effective_env = dict(self.env)
        if env:
            effective_env.update(env)
        if _safe_uuid(context.run_id) is None:
            context.run_id = str(_safe_uuid(run_id) or uuid4())
        elif run_id:
            context.run_id = str(_safe_uuid(run_id) or context.run_id)

        db_layers = await self._load_db_layers(context)
        provider_cfg = copy.deepcopy(provider if provider is not None else db_layers.get("provider"))
        model_cfg = copy.deepcopy(model if model is not None else db_layers.get("model"))
        profile_cfg = copy.deepcopy(profile if profile is not None else db_layers.get("profile"))
        agent_cfg = copy.deepcopy(agent if agent is not None else db_layers.get("agent"))
        fb_model_cfg = copy.deepcopy(
            fallback_model
            if fallback_model is not None
            else db_layers.get("fallback_model")
        )
        fb_provider_cfg = copy.deepcopy(
            fallback_provider
            if fallback_provider is not None
            else db_layers.get("fallback_provider")
        )

        provider_cfg = self._complete_provider(provider_cfg, effective_env)
        model_was_provided = model_cfg is not None
        model_cfg = self._complete_model(
            model_cfg,
            effective_env,
            legacy=not (model_was_provided or db_layers.get("model")),
        )
        if fb_model_cfg is not None:
            fb_model_cfg = self._complete_model(fb_model_cfg, effective_env, legacy=False)
            fb_provider_cfg = self._complete_provider(fb_provider_cfg, effective_env)

        agent_resolution: dict[str, Any] = {}
        if agent_cfg:
            agent_resolution = {
                "system_prompt": agent_cfg.get("system_prompt", ""),
                "tools": agent_cfg.get("tools", []),
                "tools_mode": agent_cfg.get("tools_mode", "intersect"),
                "allowed_override_fields": agent_cfg.get("allowed_override_fields", []),
                "run_params": agent_cfg.get("run_params") or {},
                "context_config": agent_cfg.get("context_config") or {},
                "output_constraints": agent_cfg.get("output_constraints") or {},
            }
            if agent_cfg.get("allowed_override_fields") is None:
                agent_resolution["allowed_override_fields"] = list(_ALL_OVERRIDEABLE)
        else:
            # legacy：未配置 Agent/Profile，保留 Request 覆盖能力
            agent_resolution = {"allowed_override_fields": list(_ALL_OVERRIDEABLE)}

        profile_resolution = self._profile_layer(profile_cfg)
        provider_resolution = {
            key: provider_cfg.get(key)
            for key in ("protocol", "base_url", "credentials", "headers", "proxy")
            if provider_cfg.get(key) is not None
        }
        model_resolution = {
            "model_id": model_cfg.get("model_id"),
            "capabilities": model_cfg.get("capabilities") or {},
            "default_params": model_cfg.get("default_params") or {},
        }
        try:
            resolved = resolve_config(
                env=effective_env,
                provider=provider_resolution,
                model=model_resolution,
                profile=profile_resolution,
                agent=agent_resolution,
                request_overrides=request_overrides,
            )
        except InvalidOverrideError as exc:
            raise LLMError(
                LLMErrorType.INVALID_REQUEST_ERROR,
                str(exc),
                retryable=False,
                error_code="invalid_override",
            ) from exc

        primary_model_string = str(model_cfg.get("model_id") or resolved.effective_params.get("model_id") or "")
        pricing = await self._pricing_for_model(model_cfg, datetime.now(UTC))
        pricing_id = _snapshot_id_of(pricing)
        model_hash = compute_model_config_hash(
            model_cfg.get("capabilities"), model_cfg.get("default_params"), pricing_id
        )
        run_uuid = UUID(context.run_id)
        try:
            run_snapshot = await records.write_snapshot(
                self.session,
                snapshot_type="run",
                snapshot_id=uuid4(),
                run_id=run_uuid,
                agent_id=context.agent_id,
                agent_key=context.agent_key or agent_cfg.get("key") if agent_cfg else context.agent_key,
                agent_version=context.agent_version or (agent_cfg.get("version") if agent_cfg else None),
                profile_id=context.profile_id,
                profile_version=context.profile_version
                or (profile_cfg.get("version") if profile_cfg else None),
                provider_id=_safe_uuid(provider_cfg.get("id")),
                model_id=_safe_uuid(model_cfg.get("id")),
                model_config_hash=model_hash,
                effective_params=resolved.effective_params,
                degraded_params={},
                config_resolution_trace=resolved.config_resolution_trace,
            )
            run_record = await records.create_run_record(
                self.session,
                context,
                run_snapshot_id=run_snapshot.snapshot_id,
                primary_model_id=_safe_uuid(model_cfg.get("id")),
                run_id=run_uuid,
            )
            await self.session.flush()
            if commit:
                await self.session.commit()
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            await self._safe_rollback()
            raise SnapshotWriteError(f"run 快照写入失败: {exc}") from exc

        frozen = FrozenRun(
            run_id=str(run_record.run_id),
            context=context,
            resolved=resolved,
            resolve_inputs={
                "env": effective_env,
                "provider": provider_resolution,
                "model": model_resolution,
                "profile": profile_resolution,
                "agent": agent_resolution,
            },
            provider=provider_cfg,
            model=model_cfg,
            fallback_model=fb_model_cfg,
            fallback_provider=fb_provider_cfg,
            run_snapshot_id=str(run_snapshot.snapshot_id),
            requested_model_id=primary_model_string,
        )
        self._runs[str(run_record.run_id)] = frozen
        return frozen

    async def finish_run(
        self,
        run_id: UUID | str,
        *,
        status: str = "succeeded",
        failure_reason: str | None = None,
        error_code: str | None = None,
        duration_ms: int | None = None,
        report_ref: dict[str, Any] | None = None,
        commit: bool = True,
    ) -> Any:
        run = await records.finish_run_record(
            self.session,
            run_id,
            status=status,
            failure_reason=failure_reason,
            error_code=error_code,
            duration_ms=duration_ms,
            report_ref=report_ref,
        )
        if run is not None:
            await self._maybe_commit(commit)
        return run

    # ------------------------------------------------------------------
    # 调用循环
    # ------------------------------------------------------------------

    async def invoke(
        self,
        context: ExecutionContext,
        request: ModelRequest | None = None,
        *,
        messages: list[dict[str, Any]] | None = None,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        request_overrides: dict[str, Any] | None = None,
        step_index: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> RuntimeInvocationResult:
        frozen = self._runs.get(str(context.run_id))
        if frozen is None:
            frozen = await self.create_run(context)
        req = request or ModelRequest(
            model_id=frozen.requested_model_id,
            messages=list(messages or []),
            tools=tools,
            response_format=response_format,
        )
        effective_step = step_index if step_index is not None else context.step_index

        overrides: dict[str, Any] = {}
        for key in ("temperature", "top_p", "max_output_tokens", "thinking", "stop"):
            value = getattr(req, key, None)
            if value is not None:
                overrides[key] = value
        if request_overrides:
            overrides.update(request_overrides)
        # request.tools 为空时由冻结工具白名单决定，不视为覆盖
        if not overrides.get("tools"):
            overrides.pop("tools", None)

        try:
            if overrides:
                call_resolved = resolve_config(
                    **frozen.resolve_inputs, request_overrides=overrides
                )
            else:
                call_resolved = frozen.resolved
            override_error: LLMError | None = None
        except InvalidOverrideError as exc:
            call_resolved = frozen.resolved
            override_error = LLMError(
                LLMErrorType.INVALID_REQUEST_ERROR,
                str(exc),
                retryable=False,
                error_code="invalid_override",
            )

        requested_model_id = frozen.requested_model_id or str(
            frozen.model.get("model_id") or ""
        )
        current_model = frozen.model
        current_provider = frozen.provider
        fallback_attempted = False
        fallback_used = False
        fallback_reason: str | None = None
        fallback_of_call_id: UUID | None = None
        attempt_index = 0
        retry_of_call_id: UUID | None = None
        last_call_id: UUID | None = None
        last_error: LLMError | None = None
        recorded_calls: list[Any] = []
        retry_policy = dict(call_resolved.effective_params.get("retry_policy") or {})
        max_retries = int(retry_policy.get("max_retries", 2))
        backoff_base_ms = int(retry_policy.get("backoff_base_ms", 500))
        backoff_max_ms = int(retry_policy.get("backoff_max_ms", 8000))
        capability_policy = str(
            call_resolved.effective_params.get("capability_policy") or "fail_fast"
        )
        total_attempts = 0

        while True:
            total_attempts += 1
            if total_attempts > max(1, max_retries + 1) * 2 + 2:
                break
            attempt_start = datetime.now(UTC)
            pricing = await self._pricing_for_model(current_model, attempt_start)
            pricing_id = _snapshot_id_of(pricing)
            model_hash = compute_model_config_hash(
                current_model.get("capabilities"),
                current_model.get("default_params"),
                pricing_id,
            )
            params = copy.deepcopy(call_resolved.effective_params)
            model_capabilities = CapabilityDeclaration.from_dict(
                current_model.get("capabilities")
            )
            params["model_id"] = str(current_model.get("model_id") or params.get("model_id") or "")
            params.setdefault("structured_output_kind", model_capabilities.structured_output_kind)
            degraded_params: dict[str, Any] = {}
            preflight_error = override_error
            preflight_tools = list(params.get("tools") or [])
            request_tools = list(req.tools or [])
            if call_resolved.tools_configured:
                allowed_names = set(preflight_tools)
                request_tools = [
                    tool
                    for tool in request_tools
                    if str((tool.get("function") or tool).get("name") or tool.get("name") or "")
                    in allowed_names
                ]
            effective_tools = request_tools
            required_tool_names = [
                str((tool.get("function") or tool).get("name") or tool.get("name") or "")
                for tool in request_tools
            ]
            raw_response_format = params.get("response_format") or req.response_format
            effective_response_format = copy.deepcopy(raw_response_format) if raw_response_format else None
            if effective_response_format and not effective_response_format.get("kind"):
                effective_response_format.setdefault(
                    "kind", model_capabilities.structured_output_kind or "prompt_json"
                )
            if effective_response_format:
                params["response_format"] = effective_response_format

            if preflight_error is None:
                preflight_error, degraded_params, effective_tools, params = (
                    self._preflight_capabilities(
                        model_capabilities,
                        params,
                        effective_tools,
                        required_tool_names,
                        effective_response_format,
                        request,
                        capability_policy,
                    )
                )
            if preflight_error is None:
                preflight_error = await self._check_budget(
                    frozen, params, pricing, req, attempt_start
                )

            call_request = self._build_model_request(
                req,
                current_model,
                params,
                effective_tools,
                effective_response_format,
            )
            snapshot_error: LLMError | None = None
            snapshot_id: UUID | None = None
            try:
                snap = await records.write_call_snapshot(
                    self.session,
                    snapshot_id=uuid4(),
                    run_id=frozen.run_id,
                    call_id=None,
                    agent_id=context.agent_id,
                    agent_key=context.agent_key or frozen.model.get("agent_key"),
                    agent_version=context.agent_version,
                    profile_id=context.profile_id,
                    profile_version=context.profile_version,
                    provider_id=_safe_uuid(current_provider.get("id")),
                    model_id=_safe_uuid(current_model.get("id")),
                    model_config_hash=model_hash,
                    effective_params=params,
                    degraded_params=degraded_params,
                    config_resolution_trace={
                        **call_resolved.config_resolution_trace,
                        "_attempt": {
                            "attempt_index": attempt_index,
                            "requested_model_id": requested_model_id,
                            "actual_model_id": str(current_model.get("model_id") or ""),
                            "fallback_used": fallback_used,
                            "degraded_params": degraded_params,
                        },
                        **(
                            {"_preflight_error": preflight_error.to_dict()}
                            if preflight_error is not None
                            else {}
                        ),
                    },
                )
                snapshot_id = snap.snapshot_id
                # 先提交快照，确保外部调用期间不持有写事务/行锁且快照已持久化
                await self.session.commit()
            except Exception as exc:  # noqa: BLE001
                logger.warning("call 快照写入失败 (fail-closed): %s", exc)
                snapshot_error = SnapshotWriteError(f"call 快照写入失败: {exc}")
                await self._safe_rollback()
                snapshot_id = None
                preflight_error = snapshot_error

            if preflight_error is None and snapshot_error is None:
                # 预检已通过且快照成功：执行 Adapter 单次尝试
                attempt_started_at = datetime.now(UTC)
                adapter = self._adapter_for(current_provider)
                adapter_config = self._adapter_config(current_provider, params)
                t0 = time.perf_counter()
                try:
                    response = await adapter.invoke(call_request, adapter_config)
                except LLMError as exc:
                    last_error = exc
                    error = exc
                    response = None
                except Exception as exc:  # noqa: BLE001
                    last_error = LLMError(
                        LLMErrorType.PROVIDER_ERROR,
                        f"Adapter 未分类异常: {exc}",
                        retryable=False,
                    )
                    error = last_error
                    response = None
                else:
                    error = None
                finished_at = datetime.now(UTC)
                if error is None and response is not None:
                    usage = (
                        response.usage
                        if isinstance(response.usage, Usage)
                        else Usage.from_dict(response.usage)
                    )
                    provider_meta = (
                        response.adapter_meta
                        if isinstance(response.adapter_meta, AdapterMeta)
                        else AdapterMeta.from_dict(response.adapter_meta)
                    )
                    provider_reported_total = (provider_meta.extra or {}).get(
                        "provider_reported_total_cost"
                    )
                    cost_source = (
                        "provider_reported"
                        if provider_reported_total is not None
                        else "estimated"
                    )
                    cost = estimate_cost(
                        usage,
                        pricing,
                        cost_source=cost_source,
                        provider_reported_total=provider_reported_total,
                    )
                    output_text = self._response_text(response)
                    call_record = await self._write_call_record(
                        frozen,
                        context,
                        current_model=current_model,
                        current_provider=current_provider,
                        snapshot_id=snapshot_id,
                        requested_model_id=requested_model_id,
                        attempt_index=attempt_index,
                        retry_of_call_id=retry_of_call_id,
                        fallback_of_call_id=fallback_of_call_id,
                        fallback_used=fallback_used,
                        fallback_reason=fallback_reason,
                        step_index=effective_step,
                        status="success",
                        response=response,
                        usage=usage,
                        cost=cost,
                        pricing=pricing,
                        adapter_protocol=current_provider.get("protocol") or adapter.protocol,
                        http_status=provider_meta.http_status,
                        provider_request_id=provider_meta.provider_request_id,
                        latency_ms=provider_meta.latency_ms
                        or int((time.perf_counter() - t0) * 1000),
                        ttft_ms=provider_meta.ttft_ms,
                        ttft_source=provider_meta.ttft_source,
                        cache=provider_meta.cache,
                        io_meta=build_io_meta(
                            self._request_text(call_request), output_text
                        ),
                        degraded_params=degraded_params,
                        started_at=attempt_started_at,
                        finished_at=finished_at,
                    )
                    recorded_calls.append(call_record)
                    last_call_id = call_record.call_id
                    await self._refresh_and_commit(frozen.run_id)
                    return RuntimeInvocationResult(
                        response=response,
                        calls=recorded_calls,
                        run_id=frozen.run_id,
                    )
                # 本次尝试失败：记录 error attempt
                assert error is not None
                error_call = await self._write_call_record(
                    frozen,
                    context,
                    current_model=current_model,
                    current_provider=current_provider,
                    snapshot_id=snapshot_id,
                    requested_model_id=requested_model_id,
                    attempt_index=attempt_index,
                    retry_of_call_id=retry_of_call_id,
                    fallback_of_call_id=fallback_of_call_id,
                    fallback_used=fallback_used,
                    fallback_reason=fallback_reason,
                    step_index=effective_step,
                    status="error",
                    response=None,
                    usage=Usage(),
                    cost=CostEstimate(
                        pricing_snapshot_id=None,
                        currency=_currency_of(pricing),
                        input_cost=None,
                        output_cost=None,
                        cached_input_cost=None,
                        reasoning_cost=None,
                        total_cost=None,
                        cost_source="estimated",
                        cost_reason="no_usage",
                    ),
                    pricing=None,
                    adapter_protocol=current_provider.get("protocol"),
                    http_status=error.http_status,
                    provider_request_id=error.provider_request_id,
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    ttft_ms=None,
                    ttft_source=None,
                    cache={},
                    io_meta=build_io_meta(self._request_text(call_request), ""),
                    degraded_params=degraded_params,
                    error_type=error.error_type,
                    error_code=error.error_code,
                    error_message=error.message[:2000],
                    started_at=attempt_started_at,
                    finished_at=finished_at,
                )
                recorded_calls.append(error_call)
                last_call_id = error_call.call_id
                await self._refresh_and_commit(frozen.run_id)
            else:
                # 预检失败 / 快照失败：写失败 attempt，不发送请求
                assert preflight_error is not None
                error = preflight_error
                last_error = error
                started_at = attempt_start
                finished_at = datetime.now(UTC)
                if snapshot_error is not None:
                    await self._safe_rollback()
                    snapshot_id = None
                error_call = await self._write_call_record(
                    frozen,
                    context,
                    current_model=current_model,
                    current_provider=current_provider,
                    snapshot_id=snapshot_id,
                    requested_model_id=requested_model_id,
                    attempt_index=attempt_index,
                    retry_of_call_id=retry_of_call_id,
                    fallback_of_call_id=fallback_of_call_id,
                    fallback_used=fallback_used,
                    fallback_reason=fallback_reason,
                    step_index=effective_step,
                    status="error",
                    response=None,
                    usage=Usage(),
                    cost=CostEstimate(
                        pricing_snapshot_id=None,
                        currency=_currency_of(pricing),
                        input_cost=None,
                        output_cost=None,
                        cached_input_cost=None,
                        reasoning_cost=None,
                        total_cost=None,
                        cost_source="estimated",
                        cost_reason="preflight_failed",
                    ),
                    pricing=None,
                    adapter_protocol=current_provider.get("protocol"),
                    http_status=error.http_status,
                    provider_request_id=error.provider_request_id,
                    latency_ms=0,
                    ttft_ms=None,
                    ttft_source=None,
                    cache={},
                    io_meta=build_io_meta(self._request_text(call_request), ""),
                    degraded_params=degraded_params,
                    error_type=error.error_type,
                    error_code=error.error_code,
                    error_message=error.message[:2000],
                    started_at=started_at,
                    finished_at=finished_at,
                )
                recorded_calls.append(error_call)
                last_call_id = error_call.call_id
                if error.error_code == "budget_exceeded":
                    await self._mark_budget_failure(frozen.run_id)
                await self._refresh_and_commit(frozen.run_id)
                error._calls = recorded_calls  # type: ignore[attr-defined]
                if not (
                    error.error_type == LLMErrorType.CAPABILITY_ERROR
                    and error.error_code == "capability_error"
                    and capability_policy == "auto_fallback"
                    and not fallback_attempted
                ):
                    raise error

            # 到这里 error 是失败尝试的 LLMError
            assert last_error is not None
            error = last_error
            error._calls = recorded_calls  # type: ignore[attr-defined]
            # auto_fallback 允许能力错误跳过重试直接尝试满足原能力的备用模型
            capability_fallback = (
                error.error_type == LLMErrorType.CAPABILITY_ERROR
                and error.error_code == "capability_error"
                and capability_policy == "auto_fallback"
            )
            if not error.retryable and not capability_fallback:
                raise error

            if error.retryable and attempt_index < max_retries:
                delay_ms = (
                    error.retry_after_ms
                    if error.retry_after_ms is not None
                    else min(backoff_max_ms, backoff_base_ms * (2**attempt_index))
                )
                if delay_ms > 0:
                    await self._sleep(min(delay_ms, 60_000) / 1000.0)
                attempt_index += 1
                retry_of_call_id = last_call_id
                continue

            # 重试耗尽：考虑主备切换；auto_fallback 允许能力错误在备用满足时切换
            if (
                not fallback_attempted
                and frozen.fallback_model is not None
                and (error.retryable or capability_fallback)
                and not (
                    error.error_type == LLMErrorType.CAPABILITY_ERROR
                    and capability_policy == "fail_fast"
                )
            ):
                fallback_attempted = True
                fb_model = frozen.fallback_model
                fb_provider = frozen.fallback_provider or current_provider
                capability_ok, reason = self._fallback_satisfies(
                    fb_model,
                    params,
                    required_tool_names,
                    effective_response_format,
                    req,
                )
                if not capability_ok:
                    fallback_error = LLMError(
                        LLMErrorType.CAPABILITY_ERROR,
                        f"备用模型不满足能力要求: {reason}",
                        retryable=False,
                        error_code="fallback_capability_mismatch",
                    )
                    await self._record_rejected_fallback(
                        frozen,
                        context,
                        fb_model=fb_model,
                        fb_provider=fb_provider,
                        requested_model_id=requested_model_id,
                        primary_last_call_id=last_call_id,
                        params=params,
                        error=fallback_error,
                        step_index=effective_step,
                    )
                    fallback_error._calls = recorded_calls  # type: ignore[attr-defined]
                    raise fallback_error
                fallback_of_call_id = last_call_id
                fallback_reason = error.error_type
                fallback_used = True
                current_model = fb_model
                current_provider = fb_provider
                attempt_index = 0
                retry_of_call_id = None
                retry_policy = dict(call_resolved.effective_params.get("retry_policy") or {})
                max_retries = int(retry_policy.get("max_retries", 2))
                continue

            raise error

        if last_error is not None:
            last_error._calls = recorded_calls  # type: ignore[attr-defined]
            raise last_error
        raise LLMError(
            LLMErrorType.PROVIDER_ERROR, "Runtime 调用未产生结果", retryable=False
        )

    # ------------------------------------------------------------------
    # 预检、记录与辅助
    # ------------------------------------------------------------------

    def _preflight_capabilities(
        self,
        capabilities: CapabilityDeclaration,
        params: dict[str, Any],
        effective_tools: list[dict[str, Any]],
        required_tool_names: list[str],
        response_format: dict[str, Any] | None,
        request: ModelRequest,
        policy: str,
    ) -> tuple[LLMError | None, dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
        degraded: dict[str, Any] = {}
        new_params = dict(params)
        tools = list(effective_tools)
        issues: list[tuple[str, str]] = []
        if required_tool_names and not capabilities.supports_tool_calling:
            issues.append(("tools", "模型不支持工具调用"))
        if (
            response_format
            and str(response_format.get("kind") or "") == "native_json_schema"
            and capabilities.structured_output_kind != "native_json_schema"
        ):
            issues.append(("structured_output_kind", "模型不支持原生 JSON Schema 结构化输出"))
        if new_params.get("thinking"):
            if capabilities.thinking_kind == "none":
                issues.append(("thinking", "模型不支持思考参数"))
            elif capabilities.thinking_kind == "reasoning_effort":
                allowed = allowed_reasoning_efforts(capabilities)
                effort = thinking_effort_value(new_params.get("thinking"))
                if allowed and effort not in allowed:
                    issues.append(
                        ("thinking", f"模型仅支持 reasoning_effort 值: {', '.join(allowed)}")
                    )
        modalities = self._message_modalities(request.messages)
        if any(modality not in capabilities.input_modalities for modality in modalities):
            issues.append(("modalities", "模型不支持请求的输入模态"))

        if issues and policy == "degrade_params":
            remaining: list[tuple[str, str]] = []
            for field_name, message in issues:
                allowed_degrade = set(capabilities.degrade_params or [])
                if field_name == "tools" and ("tools" in allowed_degrade or "tool_calling" in allowed_degrade):
                    degraded["tools"] = {"from": required_tool_names, "to": []}
                    tools = []
                    new_params["tools"] = []
                elif field_name == "thinking" and "thinking" in allowed_degrade:
                    degraded["thinking"] = {"from": new_params.get("thinking"), "to": None}
                    new_params.pop("thinking", None)
                elif field_name == "structured_output_kind" and (
                    "structured_output_kind" in allowed_degrade
                ):
                    degraded["structured_output_kind"] = {
                        "from": response_format.get("kind") if response_format else None,
                        "to": capabilities.structured_output_kind,
                    }
                    if response_format:
                        response_format = {
                            **response_format,
                            "kind": capabilities.structured_output_kind,
                        }
                        new_params["response_format"] = response_format
                else:
                    remaining.append((field_name, message))
            issues = remaining

        cap_max_output = int(capabilities.max_output_tokens or 0)
        requested_output = int(new_params.get("max_output_tokens") or 0)
        if cap_max_output and requested_output > cap_max_output:
            if policy == "degrade_params" and "max_output_tokens" in set(capabilities.degrade_params or []):
                degraded["max_output_tokens"] = {"from": requested_output, "to": cap_max_output}
                new_params["max_output_tokens"] = cap_max_output
                requested_output = cap_max_output
            else:
                issues.append(
                    ("max_output_tokens", f"请求输出 {requested_output} 超过模型上限 {cap_max_output}")
                )

        context_window = int(capabilities.context_window or 0)
        if context_window:
            estimated_input = len(self._messages_text(request.messages)) // 4
            if estimated_input + requested_output > context_window:
                issues.append(
                    (
                        "context_window",
                        f"预计输入 {estimated_input} + 输出 {requested_output} 超过模型上下文窗口 {context_window}",
                    )
                )
        if issues:
            field_name, message = issues[0]
            return (
                LLMError(
                    LLMErrorType.CAPABILITY_ERROR,
                    f"{message}（{field_name}）",
                    retryable=False,
                    error_code="capability_error",
                ),
                degraded,
                tools,
                new_params,
            )
        return None, degraded, tools, new_params

    async def _check_budget(
        self,
        frozen: FrozenRun,
        params: dict[str, Any],
        pricing: Any,
        request: ModelRequest,
        started_at: datetime,
    ) -> LLMError | None:
        budget = params.get("budget") or {}
        if not isinstance(budget, dict) or not budget:
            return None
        aggregate = await records.aggregate_run(self.session, frozen.run_id)
        cost_total = aggregate.get("cost_total") or {}
        prompt_text = self._messages_text(request.messages)
        estimated_input = max(1, len(prompt_text) // 4)
        estimated_output = int(params.get("max_output_tokens") or 1024)
        pricing_currency = _currency_of(pricing)
        projected = None
        if pricing is not None and pricing_currency:
            projected = estimate_cost(
                Usage(
                    input_tokens=estimated_input,
                    output_tokens=estimated_output,
                    total_tokens=estimated_input + estimated_output,
                ),
                pricing,
            ).total_cost
        for currency, limit_cfg in budget.items():
            if not isinstance(currency, str) or len(currency) > 8:
                continue
            limit: float | None = None
            if isinstance(limit_cfg, (int, float)):
                limit = float(limit_cfg)
            elif isinstance(limit_cfg, dict) and limit_cfg.get("limit") is not None:
                try:
                    limit = float(limit_cfg["limit"])
                except (TypeError, ValueError):
                    limit = None
            if limit is None:
                continue
            bucket = cost_total.get(currency) or {}
            current = float(bucket.get("estimated", 0.0)) + float(
                bucket.get("provider_reported", 0.0)
            )
            if current >= limit:
                return LLMError(
                    LLMErrorType.CAPABILITY_ERROR,
                    f"Run 在 {currency} 币种累计成本已达预算上限",
                    retryable=False,
                    error_code="budget_exceeded",
                )
            if pricing_currency == currency and projected is not None:
                if current + float(projected) > limit:
                    return LLMError(
                        LLMErrorType.CAPABILITY_ERROR,
                        f"下一次调用预计超出 {currency} 预算上限",
                        retryable=False,
                        error_code="budget_exceeded",
                    )
        return None

    def _fallback_satisfies(
        self,
        fallback_model: dict[str, Any],
        params: dict[str, Any],
        required_tool_names: list[str],
        response_format: dict[str, Any] | None,
        request: ModelRequest,
    ) -> tuple[bool, str]:
        cap = CapabilityDeclaration.from_dict(fallback_model.get("capabilities"))
        if required_tool_names and not cap.supports_tool_calling:
            return False, "supports_tool_calling"
        if (
            response_format
            and str(response_format.get("kind") or "") == "native_json_schema"
            and cap.structured_output_kind != "native_json_schema"
        ):
            return False, "structured_output_kind"
        if params.get("thinking"):
            if cap.thinking_kind == "none":
                return False, "thinking"
            if cap.thinking_kind == "reasoning_effort":
                allowed = allowed_reasoning_efforts(cap)
                if allowed and thinking_effort_value(params.get("thinking")) not in allowed:
                    return False, "thinking"
        modalities = self._message_modalities(request.messages)
        if any(modality not in cap.input_modalities for modality in modalities):
            return False, "input_modalities"
        requested_output = int(params.get("max_output_tokens") or 0)
        if cap.context_window:
            estimated_input = len(self._messages_text(request.messages)) // 4
            if estimated_input + requested_output > int(cap.context_window):
                return False, "context_window"
        if cap.max_output_tokens and requested_output > int(cap.max_output_tokens):
            return False, "max_output_tokens"
        return True, ""

    def _build_model_request(
        self,
        request: ModelRequest,
        model: dict[str, Any],
        params: dict[str, Any],
        tools: list[dict[str, Any]],
        response_format: dict[str, Any] | None,
    ) -> ModelRequest:
        thinking = params.get("thinking")
        if isinstance(thinking, str) and thinking.strip():
            thinking_value: Any = thinking
        elif isinstance(thinking, dict) or thinking is None:
            thinking_value = thinking
        else:
            thinking_value = str(thinking)
        return ModelRequest(
            model_id=str(model.get("model_id") or params.get("model_id") or ""),
            messages=list(request.messages),
            tools=tools if tools else None,
            tool_choice=request.tool_choice if tools else None,
            response_format=response_format,
            temperature=params.get("temperature"),
            top_p=params.get("top_p"),
            max_output_tokens=params.get("max_output_tokens"),
            thinking=thinking_value,
            stop=params.get("stop"),
            metadata={**dict(request.metadata or {}), **dict(params.get("metadata") or {})}
            if isinstance(params.get("metadata"), dict)
            else dict(request.metadata or {}),
        )

    def _adapter_for(self, provider: dict[str, Any]) -> BaseAdapter:
        if self.adapter is not None:
            return self.adapter
        protocol = str(provider.get("protocol") or "openai_compatible")
        return get_adapter(protocol)

    def _adapter_config(
        self, provider: dict[str, Any], params: dict[str, Any]
    ) -> AdapterConfig:
        credentials = provider.get("credentials") or {}
        api_key = ""
        if isinstance(credentials, dict):
            api_key = str(credentials.get("api_key") or credentials.get("token") or "")
        elif credentials:
            api_key = str(credentials)
        timeout_ms = int(params.get("timeout_ms") or 120_000)
        allowed = self.allowed_private_hosts
        if allowed is None:
            raw = self.env.get("LLM_ALLOWED_PRIVATE_HOSTS", "")
            allowed = [item.strip() for item in str(raw).split(",") if item.strip()]
        return AdapterConfig(
            protocol=str(provider.get("protocol") or "openai_compatible"),
            base_url=str(provider.get("base_url") or ""),
            api_key=api_key,
            headers=dict(provider.get("headers") or {}),
            proxy=provider.get("proxy"),
            timeout_ms=timeout_ms,
            allowed_private_hosts=allowed,
        )

    async def _write_call_record(
        self,
        frozen: FrozenRun,
        context: ExecutionContext,
        *,
        current_model: dict[str, Any],
        current_provider: dict[str, Any],
        snapshot_id: UUID | None,
        requested_model_id: str,
        attempt_index: int,
        retry_of_call_id: UUID | None,
        fallback_of_call_id: UUID | None,
        fallback_used: bool,
        fallback_reason: str | None,
        step_index: int | None,
        status: str,
        response: ModelResponse | None,
        usage: Usage,
        cost: CostEstimate,
        pricing: Any,
        adapter_protocol: str | None,
        http_status: int | None,
        provider_request_id: str | None,
        latency_ms: int | None,
        ttft_ms: int | None,
        ttft_source: str | None,
        cache: dict[str, Any],
        io_meta: dict[str, Any],
        degraded_params: dict[str, Any],
        started_at: datetime,
        finished_at: datetime,
        error_type: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> Any:
        actual_model_id = str(current_model.get("model_id") or "") or None
        if error_code == "fallback_capability_mismatch":
            actual_model_id = None
        if ttft_source != "provider_reported":
            ttft_ms = None
            ttft_source = None
        agent_id = context.agent_id or frozen.model.get("agent_id")
        try:
            record = await records.write_call_record(
                self.session,
                run_id=frozen.run_id,
                task_type=context.task_type,
                session_id=context.session_id,
                step_index=step_index,
                attempt_index=attempt_index,
                retry_of_call_id=retry_of_call_id,
                fallback_of_call_id=fallback_of_call_id,
                call_snapshot_id=snapshot_id,
                agent_id=agent_id,
                agent_key=context.agent_key or frozen.model.get("agent_key"),
                agent_version=context.agent_version or frozen.model.get("agent_version"),
                profile_id=context.profile_id,
                profile_version=context.profile_version,
                provider_id=_safe_uuid(current_provider.get("id")),
                model_id=_safe_uuid(current_model.get("id")),
                requested_model_id=requested_model_id,
                actual_model_id=actual_model_id,
                adapter_protocol=adapter_protocol,
                status=status,
                error_type=error_type,
                error_code=error_code,
                error_message=error_message,
                http_status=http_status,
                provider_request_id=provider_request_id,
                usage=usage.to_dict(),
                cache=cache,
                io_meta=io_meta,
                latency_ms=latency_ms,
                ttft_ms=ttft_ms,
                ttft_source=ttft_source,
                degraded_params=degraded_params,
                fallback_used=fallback_used,
                fallback_reason=fallback_reason,
                pricing_snapshot_id=cost.pricing_snapshot_id,
                cost_source=cost.cost_source,
                currency=cost.currency,
                input_cost=cost.input_cost,
                output_cost=cost.output_cost,
                cached_input_cost=cost.cached_input_cost,
                reasoning_cost=cost.reasoning_cost,
                total_cost=cost.total_cost,
                cost_reason=cost.cost_reason,
                started_at=started_at,
                finished_at=finished_at,
                created_at=self._next_record_ts(),
            )
            return record
        except Exception as exc:  # noqa: BLE001
            logger.error("写入调用记录失败: %s", exc)
            await self._safe_rollback()
            raise

    async def _record_rejected_fallback(
        self,
        frozen: FrozenRun,
        context: ExecutionContext,
        *,
        fb_model: dict[str, Any],
        fb_provider: dict[str, Any],
        requested_model_id: str,
        primary_last_call_id: UUID | None,
        params: dict[str, Any],
        error: LLMError,
        step_index: int | None,
    ) -> None:
        now = datetime.now(UTC)
        pricing = await self._pricing_for_model(fb_model, now)
        model_hash = compute_model_config_hash(
            fb_model.get("capabilities"), fb_model.get("default_params"), _snapshot_id_of(pricing)
        )
        try:
            snap = await records.write_call_snapshot(
                self.session,
                snapshot_id=uuid4(),
                run_id=frozen.run_id,
                agent_id=context.agent_id,
                agent_key=context.agent_key,
                agent_version=context.agent_version,
                profile_id=context.profile_id,
                profile_version=context.profile_version,
                provider_id=_safe_uuid(fb_provider.get("id")),
                model_id=_safe_uuid(fb_model.get("id")),
                model_config_hash=model_hash,
                effective_params=params,
                degraded_params={},
                config_resolution_trace={
                    **frozen.resolved.config_resolution_trace,
                    "_fallback_rejected": {"reason": error.message},
                },
            )
            await records.write_call_record(
                self.session,
                run_id=frozen.run_id,
                task_type=context.task_type,
                session_id=context.session_id,
                step_index=step_index,
                attempt_index=0,
                fallback_of_call_id=primary_last_call_id,
                call_snapshot_id=snap.snapshot_id,
                agent_id=context.agent_id,
                agent_key=context.agent_key,
                agent_version=context.agent_version,
                profile_id=context.profile_id,
                profile_version=context.profile_version,
                provider_id=_safe_uuid(fb_provider.get("id")),
                model_id=_safe_uuid(fb_model.get("id")),
                requested_model_id=requested_model_id,
                actual_model_id=None,
                adapter_protocol=fb_provider.get("protocol"),
                status="error",
                error_type=error.error_type,
                error_code=error.error_code,
                error_message=error.message[:2000],
                usage=Usage().to_dict(),
                io_meta=build_io_meta("", ""),
                latency_ms=0,
                fallback_used=True,
                fallback_reason="fallback_capability_mismatch",
                cost_source="estimated",
                cost_reason="preflight_failed",
                started_at=now,
                finished_at=now,
                created_at=self._next_record_ts(),
            )
            await self._refresh_and_commit(frozen.run_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("记录主备能力拒绝失败: %s", exc)
            await self._safe_rollback()

    async def _mark_budget_failure(self, run_id: str) -> None:
        run = await self.session.get(AnalysisRunRecord, UUID(run_id))
        if run is not None:
            now = datetime.now(UTC)
            run.status = "failed"
            run.failure_reason = "budget_exceeded"
            run.error_code = "budget_exceeded"
            run.finished_at = now
            run.last_error_at = now
            run.updated_at = now
            await self.session.flush()

    async def _refresh_and_commit(self, run_id: str) -> None:
        await records.refresh_run_aggregates(self.session, run_id)
        try:
            await self.session.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning("提交执行记录失败: %s", exc)
            await self._safe_rollback()
            raise LLMError(
                LLMErrorType.PROVIDER_ERROR,
                f"提交执行记录失败: {exc}",
                retryable=False,
                error_code="record_commit_failed",
            ) from exc

    async def _maybe_commit(self, commit: bool) -> None:
        if commit:
            await self.session.commit()

    async def _safe_rollback(self) -> None:
        try:
            await self.session.rollback()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    # DB 配置加载与加密凭据
    # ------------------------------------------------------------------

    async def _load_db_layers(self, context: ExecutionContext) -> dict[str, Any]:
        from sqlalchemy import select

        result: dict[str, Any] = {}
        try:
            def _model_available(row: LLMModel | None) -> bool:
                return bool(row and row.enabled and row.delete_state == "active")

            def _provider_available(row: LLMProvider | None) -> bool:
                return bool(row and row.enabled and row.delete_state == "active")

            agent_row = None
            profile_row = None
            model_row = None
            provider_row = None
            agent_uuid = _safe_uuid(context.agent_id)
            profile_uuid = _safe_uuid(context.profile_id)
            if agent_uuid is not None:
                agent_row = await self.session.get(Agent, agent_uuid)
                if agent_row is None or agent_row.deleted_at is not None or not agent_row.enabled:
                    raise RuntimeConfigError("Agent 不存在、已停用或已删除")
                profile_uuid = profile_uuid or agent_row.profile_id
            if profile_uuid is not None:
                profile_row = await self.session.get(AgentProfile, profile_uuid)
                if profile_row is None or profile_row.deleted_at is not None or not profile_row.enabled:
                    raise RuntimeConfigError("Profile 不存在、已停用或已删除")
                if not profile_row.primary_model_id:
                    raise RuntimeConfigError("Profile 未配置主模型")
                model_row = await self.session.get(LLMModel, profile_row.primary_model_id)
                if not _model_available(model_row):
                    raise RuntimeConfigError("Profile 绑定的主模型不存在、已停用或已删除")
            else:
                model_row = (
                    await self.session.execute(
                        select(LLMModel).where(
                            LLMModel.key == "default-chat",
                            LLMModel.enabled.is_(True),
                            LLMModel.delete_state == "active",
                        )
                    )
                ).scalar_one_or_none()
            if model_row is not None:
                provider_row = await self.session.get(LLMProvider, model_row.provider_id)
                if not _provider_available(provider_row):
                    raise RuntimeConfigError("模型绑定的 Provider 不存在、已停用或已删除")
            elif profile_row is None:
                provider_row = (
                    await self.session.execute(
                        select(LLMProvider).where(
                            LLMProvider.key == "default",
                            LLMProvider.enabled.is_(True),
                            LLMProvider.delete_state == "active",
                        )
                    )
                ).scalar_one_or_none()

            if provider_row is not None:
                result["provider"] = self._provider_dict(provider_row)
            if model_row is not None:
                result["model"] = {
                    "id": str(model_row.id),
                    "key": model_row.key,
                    "model_id": model_row.model_id,
                    "capabilities": dict(model_row.capabilities or {}),
                    "default_params": dict(model_row.default_params or {}),
                }
            if profile_row is not None:
                result["profile"] = self._profile_dict(profile_row)
                if profile_row.fallback_model_id:
                    fb_model_row = await self.session.get(
                        LLMModel, profile_row.fallback_model_id
                    )
                    if not _model_available(fb_model_row):
                        raise RuntimeConfigError("Profile 的备用模型不存在、已停用或已删除")
                    fb_provider_row = await self.session.get(
                        LLMProvider, fb_model_row.provider_id
                    )
                    if not _provider_available(fb_provider_row):
                        raise RuntimeConfigError("Profile 备用模型绑定的 Provider 不存在、已停用或已删除")
                    result["fallback_model"] = {
                        "id": str(fb_model_row.id),
                        "key": fb_model_row.key,
                        "model_id": fb_model_row.model_id,
                        "capabilities": dict(fb_model_row.capabilities or {}),
                        "default_params": dict(fb_model_row.default_params or {}),
                    }
                    result["fallback_provider"] = self._provider_dict(fb_provider_row)
            if agent_row is not None:
                result["agent"] = {
                    "id": str(agent_row.id),
                    "key": agent_row.key,
                    "version": agent_row.version,
                    "system_prompt": agent_row.system_prompt or "",
                    "profile_id": str(agent_row.profile_id) if agent_row.profile_id else None,
                    "context_config": dict(agent_row.context_config or {}),
                    "tools": list(agent_row.tools or []),
                    "tools_mode": agent_row.tools_mode or "intersect",
                    "run_params": dict(agent_row.run_params or {}),
                    "output_constraints": dict(agent_row.output_constraints or {}),
                    "allowed_override_fields": list(agent_row.allowed_override_fields or []),
                }
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001 - 无表/无库时降级为 env
            logger.debug("加载 DB LLM 配置失败，回退 env: %s", exc)
        return result

    def _provider_dict(self, row: LLMProvider) -> dict[str, Any]:
        try:
            credentials, headers, proxy = decrypt_provider_material(
                credentials_encrypted=row.credentials_encrypted,
                headers_encrypted=row.headers_encrypted,
                proxy_encrypted=row.proxy_encrypted,
            )
        except (CryptoError, MasterKeyError, json.JSONDecodeError) as exc:
            logger.warning("Provider %s 凭据解密失败: %s", row.key, exc)
            raise RuntimeConfigError(
                f"Provider {row.key} 凭据解密失败，请检查 LLM_CREDENTIAL_MASTER_KEY 配置"
            ) from exc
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

    def _profile_layer(self, profile_cfg: dict[str, Any] | None) -> dict[str, Any]:
        if not profile_cfg:
            return {}
        layer: dict[str, Any] = {
            "params": dict(profile_cfg.get("params") or {}),
        }
        for key in ("timeout_ms", "retry_policy", "budget", "capability_policy"):
            if profile_cfg.get(key) is not None:
                layer[key] = profile_cfg[key]
        return layer

    def _profile_dict(self, row: AgentProfile) -> dict[str, Any]:
        return {
            "id": str(row.id),
            "key": row.key,
            "name": row.name,
            "version": row.version,
            "primary_model_id": str(row.primary_model_id) if row.primary_model_id else None,
            "fallback_model_id": str(row.fallback_model_id) if row.fallback_model_id else None,
            "params": dict(row.params or {}),
            "budget": dict(row.budget or {}),
            "timeout_ms": row.timeout_ms,
            "retry_policy": dict(row.retry_policy or {}),
        }

    def _complete_provider(
        self, provider: dict[str, Any] | None, env: dict[str, Any]
    ) -> dict[str, Any]:
        cfg = copy.deepcopy(provider or {})
        cfg.setdefault("protocol", "openai_compatible")
        if not cfg.get("base_url"):
            cfg["base_url"] = str(env.get("LLM_BASE_URL") or "https://api.openai.com/v1")
        credentials = cfg.get("credentials")
        if not isinstance(credentials, dict):
            credentials = {"api_key": str(credentials)} if credentials else {}
        if not credentials.get("api_key") and env.get("LLM_API_KEY"):
            env_base = _normalize_base_url(env.get("LLM_BASE_URL") or "https://api.openai.com/v1")
            if _normalize_base_url(cfg.get("base_url")) == env_base:
                # 环境 Key 仅可发送到 .env 配置的默认端点，禁止被任意 Provider 复用。
                credentials["api_key"] = str(env.get("LLM_API_KEY"))
        cfg["credentials"] = credentials
        cfg.setdefault("headers", {})
        cfg.setdefault("proxy", None)
        return cfg

    def _complete_model(
        self, model: dict[str, Any] | None, env: dict[str, Any], *, legacy: bool
    ) -> dict[str, Any]:
        cfg = copy.deepcopy(model or {})
        if not cfg.get("model_id"):
            cfg["model_id"] = str(env.get("LLM_MODEL") or "gpt-4o-mini")
        if not cfg.get("capabilities"):
            cfg["capabilities"] = (
                _legacy_capabilities(env) if legacy else _default_capabilities()
            )
        default_params = dict(cfg.get("default_params") or {})
        if legacy:
            if default_params.get("temperature") is None and env.get("LLM_TEMPERATURE") is not None:
                try:
                    default_params["temperature"] = float(env["LLM_TEMPERATURE"])
                except (TypeError, ValueError):
                    pass
            if default_params.get("max_output_tokens") is None and env.get("LLM_MAX_TOKENS") is not None:
                try:
                    default_params["max_output_tokens"] = int(float(env["LLM_MAX_TOKENS"]))
                except (TypeError, ValueError):
                    pass
        cfg["default_params"] = default_params
        return cfg

    async def _pricing_for_model(
        self, model: dict[str, Any], at: datetime
    ) -> Any | None:
        snapshots = model.get("pricing_snapshots")
        if snapshots:
            from reqradar.llm.pricing import match_pricing_snapshot

            return match_pricing_snapshot(list(snapshots), at)
        single = model.get("pricing_snapshot")
        if single:
            from reqradar.llm.pricing import match_pricing_snapshot

            return match_pricing_snapshot([single], at)
        model_uuid = _safe_uuid(model.get("id"))
        if model_uuid is None:
            return None
        try:
            return await select_pricing_snapshot(self.session, model_uuid, at)
        except Exception:  # noqa: BLE001
            return None

    def _messages_text(self, messages: list[dict[str, Any]]) -> str:
        parts: list[str] = []
        for message in messages:
            content = message.get("content")
            if isinstance(content, str):
                parts.append(content)
            elif content is not None:
                parts.append(json.dumps(content, ensure_ascii=False, default=str))
            if message.get("reasoning_content"):
                parts.append(str(message["reasoning_content"]))
        return "\n".join(parts)

    def _message_modalities(self, messages: list[dict[str, Any]]) -> set[str]:
        modalities = {"text"}
        for message in messages:
            content = message.get("content")
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict):
                        part_type = str(part.get("type") or "")
                        if "image" in part_type:
                            modalities.add("image")
                        elif "audio" in part_type:
                            modalities.add("audio")
                        elif "video" in part_type:
                            modalities.add("video")
        return modalities

    def _request_text(self, request: ModelRequest) -> str:
        return self._messages_text(request.messages) + json.dumps(
            request.tools or [], ensure_ascii=False, default=str
        )

    def _response_text(self, response: ModelResponse) -> str:
        parts = [response.content or "", response.reasoning_content or ""]
        if response.tool_calls:
            parts.append(json.dumps(response.tool_calls, ensure_ascii=False, default=str))
        if response.structured_output is not None:
            parts.append(json.dumps(response.structured_output, ensure_ascii=False, default=str))
        return "\n".join(part for part in parts if part)


def _normalize_base_url(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    if parts.scheme and parts.netloc:
        return f"{parts.scheme.lower()}://{parts.netloc.lower()}{parts.path.rstrip('/')}"
    return raw.rstrip("/")


def _snapshot_id_of(pricing: Any | None) -> str | None:
    if pricing is None:
        return None
    if isinstance(pricing, dict):
        value = pricing.get("id")
    else:
        value = getattr(pricing, "id", None)
    return str(value) if value else None


def _currency_of(pricing: Any | None) -> str | None:
    if pricing is None:
        return None
    if isinstance(pricing, dict):
        value = pricing.get("currency")
    else:
        value = getattr(pricing, "currency", None)
    return str(value) if value else None
