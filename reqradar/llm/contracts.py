"""共享 LLM 执行契约：上下文、请求/响应、usage、能力声明与统一错误。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class TaskType(StrEnum):
    REQUIREMENT_ANALYSIS = "requirement_analysis"
    PRIMARY_ANALYSIS = "primary_analysis"
    REPORT_GENERATION = "report_generation"
    CONVERSATION_INTENT = "conversation_intent"
    CONVERSATION_REPLY = "conversation_reply"
    REPORT_REVIEW = "report_review"
    REVIEW_QUALITY = "review_quality"
    WIKI_ORGANIZE = "wiki_organize"
    KNOWLEDGE_CANDIDATE_DETECTION = "knowledge_candidate_detection"
    AUXILIARY_RETRIEVAL = "auxiliary_retrieval"
    AUXILIARY_SUMMARY = "auxiliary_summary"
    AUXILIARY_WIKI = "auxiliary_wiki"
    CAPABILITY_TEST = "capability_test"
    CONNECTION_TEST = "connection_test"


class LLMErrorType(StrEnum):
    CONNECTION_ERROR = "connection_error"
    AUTH_ERROR = "auth_error"
    RATE_LIMIT_ERROR = "rate_limit_error"
    TIMEOUT_ERROR = "timeout_error"
    CAPABILITY_ERROR = "capability_error"
    CONTEXT_LENGTH_ERROR = "context_length_error"
    CONTENT_FILTER_ERROR = "content_filter_error"
    PROVIDER_ERROR = "provider_error"
    INVALID_REQUEST_ERROR = "invalid_request_error"


RETRYABLE_ERROR_TYPES: frozenset[str] = frozenset(
    {
        LLMErrorType.CONNECTION_ERROR.value,
        LLMErrorType.RATE_LIMIT_ERROR.value,
        LLMErrorType.TIMEOUT_ERROR.value,
        LLMErrorType.PROVIDER_ERROR.value,
    }
)


class LLMError(Exception):
    """统一 LLM 错误（含可重试与退避元数据）。"""

    def __init__(
        self,
        error_type: LLMErrorType | str,
        message: str = "",
        *,
        retryable: bool | None = None,
        retry_after_ms: int | None = None,
        http_status: int | None = None,
        provider_request_id: str | None = None,
        error_code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.error_type = str(error_type.value if isinstance(error_type, LLMErrorType) else error_type)
        self.message = str(message or "")
        self.retryable = (
            bool(retryable)
            if retryable is not None
            else self.error_type in RETRYABLE_ERROR_TYPES
        )
        self.retry_after_ms = retry_after_ms
        self.http_status = http_status
        self.provider_request_id = provider_request_id
        self.error_code = error_code or self.error_type
        self.details = dict(details or {})
        super().__init__(self.format())

    def format(self) -> str:
        return f"{self.error_type}: {self.message}" if self.message else self.error_type

    def to_dict(self) -> dict[str, Any]:
        return {
            "error_type": self.error_type,
            "error_code": self.error_code,
            "message": self.message,
            "retryable": self.retryable,
            "retry_after_ms": self.retry_after_ms,
            "http_status": self.http_status,
            "provider_request_id": self.provider_request_id,
            "details": self.details,
        }


def llm_error_from_http_status(
    status: int,
    message: str = "",
    *,
    retry_after_ms: int | None = None,
    provider_request_id: str | None = None,
) -> LLMError:
    """将 HTTP 状态码映射为统一错误类型。"""
    lowered = (message or "").lower()
    if status in (401, 403):
        error_type = LLMErrorType.AUTH_ERROR
    elif status == 429:
        error_type = LLMErrorType.RATE_LIMIT_ERROR
    elif status in (408, 504):
        error_type = LLMErrorType.TIMEOUT_ERROR
    elif status == 413 or "context length" in lowered or "too many tokens" in lowered:
        error_type = LLMErrorType.CONTEXT_LENGTH_ERROR
    elif status in (400, 422, 404, 405):
        if "content filter" in lowered or "content_filter" in lowered:
            error_type = LLMErrorType.CONTENT_FILTER_ERROR
        else:
            error_type = LLMErrorType.INVALID_REQUEST_ERROR
    elif status >= 500:
        error_type = LLMErrorType.PROVIDER_ERROR
    else:
        error_type = LLMErrorType.PROVIDER_ERROR
    return LLMError(
        error_type,
        message or f"HTTP {status}",
        retry_after_ms=retry_after_ms,
        http_status=status,
        provider_request_id=provider_request_id,
    )


@dataclass
class CapabilityDeclaration:
    """Model 能力声明（默认 prompt_json，不默认 native_json_schema）。"""

    input_modalities: list[str] = field(default_factory=lambda: ["text"])
    output_modalities: list[str] = field(default_factory=lambda: ["text"])
    structured_output_kind: str = "prompt_json"
    supports_tool_calling: bool = False
    thinking_kind: str = "none"
    requires_reasoning_content_passthrough: bool = False
    max_tokens_includes_reasoning: bool = False
    cache_kind: str = "none"
    context_window: int = 128000
    max_output_tokens: int = 8192
    degrade_params: list[str] = field(default_factory=list)
    provider_extensions: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> CapabilityDeclaration:
        raw = dict(data or {})
        return cls(
            input_modalities=list(raw.get("input_modalities") or ["text"]),
            output_modalities=list(raw.get("output_modalities") or ["text"]),
            structured_output_kind=str(raw.get("structured_output_kind") or "prompt_json"),
            supports_tool_calling=bool(raw.get("supports_tool_calling", False)),
            thinking_kind=str(raw.get("thinking_kind") or "none"),
            requires_reasoning_content_passthrough=bool(
                raw.get("requires_reasoning_content_passthrough", False)
            ),
            max_tokens_includes_reasoning=bool(
                raw.get("max_tokens_includes_reasoning", False)
            ),
            cache_kind=str(raw.get("cache_kind") or "none"),
            context_window=int(raw.get("context_window") or 128000),
            max_output_tokens=int(raw.get("max_output_tokens") or 8192),
            degrade_params=list(raw.get("degrade_params") or []),
            provider_extensions=dict(raw.get("provider_extensions") or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_modalities": list(self.input_modalities),
            "output_modalities": list(self.output_modalities),
            "structured_output_kind": self.structured_output_kind,
            "supports_tool_calling": self.supports_tool_calling,
            "thinking_kind": self.thinking_kind,
            "requires_reasoning_content_passthrough": self.requires_reasoning_content_passthrough,
            "max_tokens_includes_reasoning": self.max_tokens_includes_reasoning,
            "cache_kind": self.cache_kind,
            "context_window": self.context_window,
            "max_output_tokens": self.max_output_tokens,
            "degrade_params": list(self.degrade_params),
            "provider_extensions": dict(self.provider_extensions),
        }


def thinking_effort_value(thinking: Any) -> str | None:
    """提取 thinking 配置中的 effort 字符串（兼容字符串与 dict 形式）。"""
    if thinking is None:
        return None
    if isinstance(thinking, str):
        return thinking.strip() or None
    if isinstance(thinking, dict):
        for key in ("effort", "level"):
            raw = thinking.get(key)
            if raw not in (None, ""):
                return str(raw).strip() or None
        return None
    return str(thinking).strip() or None


def allowed_reasoning_efforts(
    capabilities: dict[str, Any] | CapabilityDeclaration | None,
) -> list[str]:
    """读取 Model provider_extensions 中声明的允许 reasoning_effort 档位。"""
    caps = (
        capabilities.to_dict()
        if isinstance(capabilities, CapabilityDeclaration)
        else dict(capabilities or {})
    )
    extensions = caps.get("provider_extensions") or {}
    if not isinstance(extensions, dict):
        return []
    candidates: list[Any] = [
        extensions.get("reasoning_effort_values"),
        extensions.get("allowed_reasoning_effort"),
        extensions.get("allowed_reasoning_efforts"),
        extensions.get("reasoning_effort_allowed_values"),
    ]
    nested = extensions.get("reasoning_effort")
    if isinstance(nested, dict):
        candidates.extend([nested.get("allowed"), nested.get("values")])
    elif isinstance(nested, list):
        candidates.append(nested)
    for candidate in candidates:
        if isinstance(candidate, (list, tuple)):
            values = [str(item).strip() for item in candidate if str(item).strip()]
            if values:
                return values
    return []


def compute_model_config_hash(
    capabilities: dict[str, Any] | CapabilityDeclaration | None,
    default_params: dict[str, Any] | None,
    pricing_snapshot_id: str | None = None,
) -> str:
    """模型能力声明 + 默认参数 + 定价快照 id 的稳定哈希。"""
    caps = (
        capabilities.to_dict()
        if isinstance(capabilities, CapabilityDeclaration)
        else CapabilityDeclaration.from_dict(capabilities).to_dict()
    )
    payload = {
        "capabilities": caps,
        "default_params": default_params or {},
        "pricing_snapshot_id": str(pricing_snapshot_id) if pricing_snapshot_id else None,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass
class ExecutionContext:
    run_id: str
    task_type: TaskType | str
    project_id: str | None = None
    requirement_id: str | None = None
    agent_id: str | None = None
    agent_version: int | None = None
    agent_key: str | None = None
    profile_id: str | None = None
    profile_version: int | None = None
    session_id: str | None = None
    step_index: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    triggered_by: str | None = None

    def __post_init__(self) -> None:
        self.run_id = str(self.run_id)
        self.task_type = str(
            self.task_type.value if isinstance(self.task_type, TaskType) else self.task_type
        )
        for attr in (
            "project_id",
            "requirement_id",
            "agent_id",
            "profile_id",
            "session_id",
        ):
            value = getattr(self, attr)
            if value is not None:
                setattr(self, attr, str(value))

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "task_type": self.task_type,
            "project_id": self.project_id,
            "requirement_id": self.requirement_id,
            "agent_id": self.agent_id,
            "agent_version": self.agent_version,
            "agent_key": self.agent_key,
            "profile_id": self.profile_id,
            "profile_version": self.profile_version,
            "session_id": self.session_id,
            "step_index": self.step_index,
            "metadata": dict(self.metadata),
            "triggered_by": self.triggered_by,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExecutionContext:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class LegacyExecutionContext(ExecutionContext):
    """未配置 Agent/Profile 时的 legacy 上下文（按 .env 默认 Provider/Model）。"""

    task_type: TaskType | str = TaskType.REQUIREMENT_ANALYSIS
    metadata: dict[str, Any] = field(default_factory=lambda: {"legacy": True})

    def __init__(
        self,
        run_id: str,
        *,
        task_type: TaskType | str = TaskType.REQUIREMENT_ANALYSIS,
        project_id: str | None = None,
        requirement_id: str | None = None,
        session_id: str | None = None,
        step_index: int | None = None,
        metadata: dict[str, Any] | None = None,
        triggered_by: str | None = None,
    ) -> None:
        super().__init__(
            run_id=run_id,
            task_type=task_type,
            project_id=project_id,
            requirement_id=requirement_id,
            agent_id=None,
            agent_version=None,
            agent_key=None,
            profile_id=None,
            profile_version=None,
            session_id=session_id,
            step_index=step_index,
            metadata={"legacy": True, **(metadata or {})},
            triggered_by=triggered_by,
        )


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None

    def normalized_total(self) -> int:
        if self.total_tokens is not None:
            return int(self.total_tokens)
        return int(self.input_tokens or 0) + int(self.output_tokens or 0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": int(self.input_tokens or 0),
            "output_tokens": int(self.output_tokens or 0),
            "cached_input_tokens": self.cached_input_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "total_tokens": self.normalized_total(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Usage:
        raw = dict(data or {})
        return cls(
            input_tokens=int(raw.get("input_tokens") or 0),
            output_tokens=int(raw.get("output_tokens") or 0),
            cached_input_tokens=raw.get("cached_input_tokens"),
            reasoning_tokens=raw.get("reasoning_tokens"),
            total_tokens=raw.get("total_tokens"),
        )


def merge_usage(target: dict[str, Any], usage: Usage | dict[str, Any]) -> dict[str, Any]:
    """累加 run 级 usage；cached/reasoning 仅在有值时累加。"""
    current = Usage.from_dict(target)
    incoming = usage if isinstance(usage, Usage) else Usage.from_dict(usage)
    merged = Usage(
        input_tokens=current.input_tokens + incoming.input_tokens,
        output_tokens=current.output_tokens + incoming.output_tokens,
        cached_input_tokens=_sum_nullable(
            current.cached_input_tokens, incoming.cached_input_tokens
        ),
        reasoning_tokens=_sum_nullable(current.reasoning_tokens, incoming.reasoning_tokens),
        total_tokens=current.normalized_total() + incoming.normalized_total(),
    )
    return merged.to_dict()


def _sum_nullable(left: int | None, right: int | None) -> int | None:
    if left is None and right is None:
        return None
    return int(left or 0) + int(right or 0)


@dataclass
class AdapterMeta:
    protocol: str | None = None
    http_status: int | None = None
    provider_request_id: str | None = None
    latency_ms: int | None = None
    ttft_ms: int | None = None
    ttft_source: str | None = None
    cache: dict[str, Any] = field(default_factory=dict)
    raw_model_id: str | None = None
    assistant_message: dict[str, Any] | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol": self.protocol,
            "http_status": self.http_status,
            "provider_request_id": self.provider_request_id,
            "latency_ms": self.latency_ms,
            "ttft_ms": self.ttft_ms,
            "ttft_source": self.ttft_source,
            "cache": dict(self.cache),
            "raw_model_id": self.raw_model_id,
            "assistant_message": self.assistant_message,
            "extra": dict(self.extra),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | AdapterMeta | None) -> AdapterMeta:
        if isinstance(data, AdapterMeta):
            return data
        raw = dict(data or {})
        return cls(
            protocol=raw.get("protocol"),
            http_status=raw.get("http_status"),
            provider_request_id=raw.get("provider_request_id"),
            latency_ms=raw.get("latency_ms"),
            ttft_ms=raw.get("ttft_ms"),
            ttft_source=raw.get("ttft_source"),
            cache=dict(raw.get("cache") or {}),
            raw_model_id=raw.get("raw_model_id"),
            assistant_message=raw.get("assistant_message"),
            extra=dict(raw.get("extra") or {}),
        )


@dataclass
class ModelRequest:
    model_id: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    tools: list[dict[str, Any]] | None = None
    tool_choice: str | dict[str, Any] | None = None
    response_format: dict[str, Any] | None = None
    temperature: float | None = None
    top_p: float | None = None
    max_output_tokens: int | None = None
    thinking: dict[str, Any] | str | None = None
    stop: list[str] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "messages": self.messages,
            "tools": self.tools,
            "tool_choice": self.tool_choice,
            "response_format": self.response_format,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "max_output_tokens": self.max_output_tokens,
            "thinking": self.thinking,
            "stop": self.stop,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ModelRequest:
        return cls(
            model_id=str(data.get("model_id") or ""),
            messages=list(data.get("messages") or []),
            tools=data.get("tools"),
            tool_choice=data.get("tool_choice"),
            response_format=data.get("response_format"),
            temperature=data.get("temperature"),
            top_p=data.get("top_p"),
            max_output_tokens=data.get("max_output_tokens"),
            thinking=data.get("thinking"),
            stop=data.get("stop"),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass
class ModelResponse:
    content: str | None = None
    reasoning_content: str | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    structured_output: Any = None
    finish_reason: str | None = None
    usage: Usage = field(default_factory=Usage)
    adapter_meta: AdapterMeta = field(default_factory=AdapterMeta)
    assistant_message: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "reasoning_content": self.reasoning_content,
            "tool_calls": self.tool_calls,
            "structured_output": self.structured_output,
            "finish_reason": self.finish_reason,
            "usage": self.usage.to_dict(),
            "adapter_meta": self.adapter_meta.to_dict(),
            "assistant_message": self.assistant_message,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ModelResponse:
        return cls(
            content=data.get("content"),
            reasoning_content=data.get("reasoning_content"),
            tool_calls=list(data.get("tool_calls") or []),
            structured_output=data.get("structured_output"),
            finish_reason=data.get("finish_reason"),
            usage=Usage.from_dict(data.get("usage")),
            adapter_meta=AdapterMeta.from_dict(data.get("adapter_meta")),
            assistant_message=data.get("assistant_message"),
        )


def build_io_meta(input_text: str | None, output_text: str | None) -> dict[str, Any]:
    """仅保存字符数、哈希与脱敏标记，不保存正文。"""
    input_value = input_text or ""
    output_value = output_text or ""
    return {
        "input_chars": len(input_value),
        "output_chars": len(output_value),
        "input_hash": hashlib.sha256(input_value.encode("utf-8")).hexdigest(),
        "output_hash": hashlib.sha256(output_value.encode("utf-8")).hexdigest(),
        "input_redacted": False,
        "output_redacted": False,
    }
