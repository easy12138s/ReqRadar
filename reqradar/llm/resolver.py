"""配置解析链：连接字段仅 .env/Provider，执行策略字段 L0→L4 白名单覆盖。"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from reqradar.llm.contracts import allowed_reasoning_efforts, thinking_effort_value


class InvalidOverrideError(ValueError):
    """越权/非法字段覆盖（错误码 invalid_override）。"""

    code = "invalid_override"

    def __init__(self, field_name: str, layer: str, message: str = "") -> None:
        self.field_name = field_name
        self.layer = layer
        detail = message or f"字段 {field_name} 不允许在 {layer} 层覆盖"
        super().__init__(f"invalid_override: {detail}")


CONNECTION_FIELDS: dict[str, dict[str, Any]] = {
    "protocol": {"levels": frozenset({"env", "provider"}), "merge": "replace"},
    "base_url": {"levels": frozenset({"env", "provider"}), "merge": "replace"},
    "credentials": {"levels": frozenset({"env", "provider"}), "merge": "replace"},
    "headers": {"levels": frozenset({"env", "provider"}), "merge": "replace"},
    "proxy": {"levels": frozenset({"env", "provider"}), "merge": "replace"},
}

_EXECUTION_LEVELS = frozenset({"env", "model", "profile", "agent", "request"})

FIELD_REGISTRY: dict[str, dict[str, Any]] = {
    **CONNECTION_FIELDS,
    "model_id": {"levels": _EXECUTION_LEVELS, "merge": "replace"},
    "structured_output_kind": {"levels": frozenset({"model"}), "merge": "replace"},
    "input_modalities": {"levels": frozenset({"model"}), "merge": "replace"},
    "output_modalities": {"levels": frozenset({"model"}), "merge": "replace"},
    "temperature": {"levels": _EXECUTION_LEVELS, "merge": "replace"},
    "top_p": {"levels": _EXECUTION_LEVELS, "merge": "replace"},
    "max_output_tokens": {"levels": _EXECUTION_LEVELS, "merge": "replace"},
    "thinking": {"levels": _EXECUTION_LEVELS, "merge": "shallow_dict"},
    "stop": {"levels": _EXECUTION_LEVELS, "merge": "replace"},
    "response_format": {"levels": _EXECUTION_LEVELS, "merge": "shallow_dict"},
    "tools": {"levels": _EXECUTION_LEVELS, "merge": "tools"},
    "tools_mode": {"levels": _EXECUTION_LEVELS, "merge": "replace"},
    "timeout_ms": {"levels": _EXECUTION_LEVELS, "merge": "replace"},
    "retry_policy": {"levels": _EXECUTION_LEVELS, "merge": "shallow_dict"},
    "budget": {"levels": _EXECUTION_LEVELS, "merge": "shallow_dict"},
    "capability_policy": {"levels": _EXECUTION_LEVELS, "merge": "replace"},
    "degraded_params": {"levels": _EXECUTION_LEVELS, "merge": "shallow_dict"},
    "allowed_override_fields": {"levels": frozenset({"agent"}), "merge": "replace"},
    "system_prompt": {"levels": frozenset({"agent"}), "merge": "replace"},
    "context": {"levels": frozenset({"agent"}), "merge": "shallow_dict"},
    "output_constraints": {"levels": frozenset({"agent"}), "merge": "shallow_dict"},
}

_FIELD_ALIASES = {
    "model": "model_id",
    "max_tokens": "max_output_tokens",
    "max_output_max_tokens": "max_output_tokens",
    "reasoning_effort": "thinking",
    "retry": "retry_policy",
    "context_config": "context",
}

_LAYER_LABELS = {
    "env": "L0.env",
    "provider": "provider",
    "model": "L1.model",
    "profile": "L2.profile",
    "agent": "L3.agent",
    "request": "L4.request",
}


@dataclass
class ResolvedConfig:
    effective_params: dict[str, Any] = field(default_factory=dict)
    connection_config: dict[str, Any] = field(default_factory=dict)
    config_resolution_trace: dict[str, dict[str, Any]] = field(default_factory=dict)
    tools: list[str] = field(default_factory=list)
    tools_mode: str = "intersect"
    tools_configured: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "effective_params": copy.deepcopy(self.effective_params),
            "connection_config": copy.deepcopy(self.connection_config),
            "config_resolution_trace": copy.deepcopy(self.config_resolution_trace),
            "tools": list(self.tools),
            "tools_mode": self.tools_mode,
            "tools_configured": self.tools_configured,
        }


def _normalize_key(key: str) -> str:
    return _FIELD_ALIASES.get(str(key), str(key))


def _check_fields(layer: str, data: dict[str, Any] | None) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for raw_key, value in (data or {}).items():
        key = _normalize_key(raw_key)
        spec = FIELD_REGISTRY.get(key)
        if spec is None:
            raise InvalidOverrideError(key, layer, f"未知或不允许的字段 {key}（{layer}）")
        if layer not in spec["levels"]:
            raise InvalidOverrideError(
                key, layer, f"字段 {key} 不允许在 {layer} 层覆盖"
            )
        normalized[key] = value
    return normalized


def validate_layer_fields(layer: str, data: dict[str, Any] | None) -> dict[str, Any]:
    """保存配置前校验某层字段是否越权（如 Agent 写 base_url）。"""
    return _check_fields(layer, data)


_AGENT_METADATA_KEYS = {
    "id",
    "key",
    "name",
    "role",
    "model_role",
    "profile_id",
    "enabled",
    "deleted_at",
    "version",
    "created_by",
    "updated_by",
    "created_at",
    "updated_at",
    "run_params",
    "context_config",
    "change_summary",
}
_PROFILE_METADATA_KEYS = {
    "id",
    "key",
    "name",
    "description",
    "primary_model_id",
    "fallback_model_id",
    "enabled",
    "deleted_at",
    "version",
    "created_by",
    "updated_by",
    "created_at",
    "updated_at",
    "params",
    "change_summary",
    "budget",
    "timeout_ms",
    "retry_policy",
    "capability_policy",
}


_RUN_PARAMS_BUDGET_KEYS = frozenset(
    {
        "max_rounds",
        "max_tool_calls",
        "max_no_progress_rounds",
        "max_consecutive_failures",
        "max_sub_run_depth",
        "max_duration_seconds",
        "token_budget",
    }
)


def _validate_run_params(run_params: dict[str, Any]) -> None:
    direct: dict[str, Any] = {}
    for key, value in run_params.items():
        if key in ("default", "by_run_type"):
            continue
        direct[key] = value
    if direct:
        _check_fields("agent", direct)
    if "default" in run_params:
        default_params = run_params.get("default") or {}
        if not isinstance(default_params, dict):
            raise InvalidOverrideError("default", "agent", "run_params.default 必须为对象")
        budget_only = {k: v for k, v in default_params.items() if k not in _RUN_PARAMS_BUDGET_KEYS}
        if budget_only:
            _check_fields("agent", budget_only)
    if "by_run_type" in run_params:
        by_type = run_params.get("by_run_type") or {}
        if not isinstance(by_type, dict):
            raise InvalidOverrideError("by_run_type", "agent", "run_params.by_run_type 必须为对象")
        for run_type, values in by_type.items():
            if not isinstance(values, dict):
                raise InvalidOverrideError("by_run_type", "agent", f"by_run_type.{run_type} 必须为对象")
            other = {k: v for k, v in values.items() if k not in _RUN_PARAMS_BUDGET_KEYS}
            if other:
                _check_fields("agent", other)


def validate_agent_payload(data: dict[str, Any]) -> None:
    """校验 Agent 顶层与 run_params 无越权字段（支持 default/by_run_type 预算覆盖）。"""
    fields = {k: v for k, v in data.items() if k not in _AGENT_METADATA_KEYS}
    _check_fields("agent", fields)
    if isinstance(data.get("run_params"), dict):
        _validate_run_params(data["run_params"])


def validate_profile_payload(data: dict[str, Any]) -> None:
    """校验 Profile 顶层与 params 无连接字段/越权字段。"""
    fields = {k: v for k, v in data.items() if k not in _PROFILE_METADATA_KEYS}
    # 顶层预算/超时/重试字段属于 Profile 允许范围，按 profile 层校验
    _check_fields("profile", fields)
    if isinstance(data.get("params"), dict):
        _check_fields("profile", data["params"])


def _env_defaults(env: dict[str, Any] | None) -> dict[str, Any]:
    raw = dict(env or {})
    mapping = {
        "LLM_MODEL": "model_id",
        "LLM_TEMPERATURE": "temperature",
        "LLM_MAX_TOKENS": "max_output_tokens",
        "LLM_REASONING_EFFORT": "thinking",
        "LLM_TOP_P": "top_p",
        "LLM_TIMEOUT_MS": "timeout_ms",
    }
    defaults: dict[str, Any] = {}
    for env_key, field_name in mapping.items():
        if raw.get(env_key) in (None, ""):
            continue
        value = raw[env_key]
        if field_name in ("temperature", "top_p"):
            try:
                value = float(value)
            except (TypeError, ValueError):
                continue
        elif field_name in ("max_output_tokens", "timeout_ms"):
            try:
                value = int(float(value))
            except (TypeError, ValueError):
                continue
        defaults[field_name] = value
    return defaults


def resolve_config(
    *,
    env: dict[str, Any] | None = None,
    provider: dict[str, Any] | None = None,
    model: dict[str, Any] | None = None,
    profile: dict[str, Any] | None = None,
    agent: dict[str, Any] | None = None,
    request_overrides: dict[str, Any] | None = None,
) -> ResolvedConfig:
    """按字段注册表解析连接字段与执行策略字段，生成最终值与 trace。"""
    provider_data = _check_fields("provider", provider) if provider else {}
    model_data = dict(model or {})
    model_id = model_data.get("model_id")
    capabilities = dict(model_data.get("capabilities") or {})
    model_layer: dict[str, Any] = {}
    if model_id:
        model_layer["model_id"] = model_id
    for key, value in (model_data.get("default_params") or {}).items():
        normalized = _normalize_key(key)
        model_layer[normalized] = value
    thinking_kind = "none"
    if capabilities:
        if capabilities.get("structured_output_kind") is not None:
            model_layer["structured_output_kind"] = capabilities["structured_output_kind"]
        else:
            model_layer["structured_output_kind"] = "prompt_json"
        if capabilities.get("input_modalities") is not None:
            model_layer["input_modalities"] = list(capabilities["input_modalities"])
        if capabilities.get("output_modalities") is not None:
            model_layer["output_modalities"] = list(capabilities["output_modalities"])
        thinking_kind = str(capabilities.get("thinking_kind") or "none")
        if thinking_kind == "reasoning_effort" and "thinking" not in model_layer:
            extensions = capabilities.get("provider_extensions") or {}
            if isinstance(extensions, dict) and extensions.get("default_reasoning_effort"):
                model_layer["thinking"] = str(extensions["default_reasoning_effort"])
        if capabilities.get("degrade_params") is not None and not model_layer.get(
            "degraded_params"
        ):
            pass
    model_layer = _check_fields("model", model_layer)

    profile_data = dict(profile or {})
    profile_layer: dict[str, Any] = {}
    for top_key in ("timeout_ms", "retry_policy", "budget", "capability_policy"):
        if profile_data.get(top_key) is not None:
            profile_layer[top_key] = profile_data[top_key]
    for key, value in (profile_data.get("params") or {}).items():
        profile_layer[_normalize_key(key)] = value
    profile_layer = _check_fields("profile", profile_layer)

    agent_data = dict(agent or {})
    agent_layer: dict[str, Any] = {}
    for top_key in (
        "system_prompt",
        "tools",
        "tools_mode",
        "allowed_override_fields",
        "output_constraints",
    ):
        if top_key in agent_data and agent_data.get(top_key) is not None:
            agent_layer[top_key] = agent_data[top_key]
    if agent_data.get("context_config") is not None:
        agent_layer["context"] = agent_data["context_config"]
    for key, value in (agent_data.get("run_params") or {}).items():
        if key in ("default", "by_run_type"):
            continue
        agent_layer[_normalize_key(key)] = value
    agent_layer = _check_fields("agent", agent_layer)

    allowed_override = set(agent_layer.get("allowed_override_fields") or [])
    request_layer = _check_fields(
        "request",
        {
            _normalize_key(k): v
            for k, v in (request_overrides or {}).items()
            if v is not None
        },
    )
    for key in request_layer:
        if key not in allowed_override:
            raise InvalidOverrideError(
                key, "request", f"Request 字段 {key} 未被 allowed_override_fields 允许"
            )

    env_layer = _env_defaults(env)
    env_layer = _check_fields("env", env_layer)
    if capabilities:
        if thinking_kind == "none":
            # 全局环境默认不得把思考参数注入不支持思考的 Model。
            env_layer.pop("thinking", None)
        elif thinking_kind == "reasoning_effort":
            allowed = allowed_reasoning_efforts(capabilities)
            env_effort = thinking_effort_value(env_layer.get("thinking"))
            if env_layer.get("thinking") is not None and allowed and env_effort not in allowed:
                env_layer.pop("thinking", None)

    trace: dict[str, dict[str, Any]] = {}
    connection_config: dict[str, Any] = {}
    for key in CONNECTION_FIELDS:
        value = env_layer.get(key)
        source = "L0.env"
        if provider_data.get(key) is not None:
            value = provider_data[key]
            source = "provider"
        if value is not None:
            connection_config[key] = value
            trace[key] = {"value": value if key not in ("credentials", "headers") else "***", "source": source}

    layers: list[tuple[str, dict[str, Any]]] = [
        ("env", env_layer),
        ("model", model_layer),
        ("profile", profile_layer),
        ("agent", agent_layer),
        ("request", request_layer),
    ]
    effective: dict[str, Any] = {}
    tool_layers: dict[str, list[str]] = {}
    tools_mode = "intersect"
    for layer_name, layer_values in layers:
        for key, value in layer_values.items():
            if key in CONNECTION_FIELDS:
                continue
            spec = FIELD_REGISTRY[key]
            if key == "tools":
                tool_layers[layer_name] = list(value or [])
                trace[key] = {"value": list(value or []), "source": _LAYER_LABELS[layer_name]}
                continue
            if key == "tools_mode":
                tools_mode = str(value or "intersect")
                effective[key] = tools_mode
                trace[key] = {"value": tools_mode, "source": _LAYER_LABELS[layer_name]}
                continue
            merge = spec["merge"]
            if merge == "shallow_dict" and isinstance(value, dict):
                existing = effective.get(key)
                merged = dict(existing) if isinstance(existing, dict) else {}
                merged.update(value)
                effective[key] = merged
            else:
                effective[key] = copy.deepcopy(value)
            trace[key] = {
                "value": effective[key] if key != "system_prompt" else "[agent]",
                "source": _LAYER_LABELS[layer_name],
            }

    resolved_tools: list[str]
    tools_configured = bool(tool_layers)
    if tools_mode == "replace":
        selected: list[str] = []
        for layer_name in ("request", "agent", "profile", "model"):
            if layer_name in tool_layers:
                selected = list(tool_layers[layer_name])
                break
        resolved_tools = selected
    else:
        lower: list[str] | None = None
        for layer_name in ("model", "profile", "agent", "request"):
            if layer_name not in tool_layers:
                continue
            current = tool_layers[layer_name]
            if lower is None:
                lower = list(current)
            else:
                lower = [name for name in lower if name in set(current)]
        resolved_tools = lower or []
    effective["tools"] = resolved_tools
    if "tools" not in trace:
        trace["tools"] = {"value": resolved_tools, "source": "L0.env"}
    else:
        # trace tools 记录最终交集结果（来源保留最具体提供层）
        last_source = trace["tools"]["source"]
        trace["tools"] = {"value": resolved_tools, "source": last_source}
    effective["tools_mode"] = tools_mode
    if "structured_output_kind" in effective:
        effective["structured_output_kind"] = (
            effective["structured_output_kind"] or "prompt_json"
        )
    return ResolvedConfig(
        effective_params=effective,
        connection_config=connection_config,
        config_resolution_trace=trace,
        tools=resolved_tools,
        tools_mode=tools_mode,
        tools_configured=tools_configured,
    )


def parse_trace_sources(trace: dict[str, dict[str, Any]]) -> dict[str, str]:
    return {key: str(val.get("source") or "") for key, val in trace.items()}
