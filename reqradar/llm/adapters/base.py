"""Adapter 协议：仅负责单次尝试，不重试、不切换主备、不写记录。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from reqradar.llm.contracts import ModelRequest, ModelResponse


@dataclass
class AdapterConfig:
    protocol: str = "openai_compatible"
    base_url: str = ""
    api_key: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    proxy: str | None = None
    timeout_ms: int = 120000
    max_response_bytes: int = 10 * 1024 * 1024
    allowed_private_hosts: list[str] | None = None


@runtime_checkable
class Adapter(Protocol):
    protocol: str

    async def invoke(self, request: ModelRequest, config: AdapterConfig) -> ModelResponse: ...

    async def test_connection(
        self, config: AdapterConfig, model_id: str = ""
    ) -> ModelResponse: ...

    async def test_capabilities(
        self, request: ModelRequest, config: AdapterConfig
    ) -> ModelResponse: ...


class BaseAdapter:
    protocol: str = "openai_compatible"

    async def invoke(self, request: ModelRequest, config: AdapterConfig) -> ModelResponse:
        raise NotImplementedError

    async def test_connection(
        self, config: AdapterConfig, model_id: str = ""
    ) -> ModelResponse:
        request = ModelRequest(
            model_id=model_id or "default",
            messages=[{"role": "user", "content": "ping"}],
            max_output_tokens=32,
            temperature=0,
        )
        return await self.invoke(request, config)

    async def test_capabilities(
        self, request: ModelRequest, config: AdapterConfig
    ) -> ModelResponse:
        return await self.invoke(request, config)


ADAPTER_REGISTRY: dict[str, type[BaseAdapter]] = {}


def register_adapter(protocol: str):
    def decorator(cls: type[BaseAdapter]) -> type[BaseAdapter]:
        cls.protocol = protocol
        ADAPTER_REGISTRY[protocol] = cls
        return cls

    return decorator


def get_adapter(protocol: str, **kwargs) -> BaseAdapter:
    from reqradar.llm.adapters import fake, openai_compatible  # noqa: F401

    cls = ADAPTER_REGISTRY.get(protocol)
    if cls is None:
        raise ValueError(f"unsupported adapter protocol: {protocol}")
    return cls(**kwargs)
