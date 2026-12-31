"""测试用 Fake Adapter（第二协议实现，支持脚本化响应/错误）。"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from reqradar.llm.adapters.base import AdapterConfig, BaseAdapter, register_adapter
from reqradar.llm.contracts import LLMError, ModelRequest, ModelResponse


@register_adapter("fake")
class FakeAdapter(BaseAdapter):
    """按脚本返回响应或抛出错误的单次尝试 Adapter。"""

    protocol = "fake"

    def __init__(self, responses: Iterable[ModelResponse | LLMError | Exception | dict[str, Any]] | None = None) -> None:
        self._responses = list(responses or [])
        self.calls: list[ModelRequest] = []

    def queue(self, item: ModelResponse | LLMError | Exception | dict[str, Any]) -> None:
        self._responses.append(item)

    async def invoke(self, request: ModelRequest, config: AdapterConfig) -> ModelResponse:
        self.calls.append(request)
        if not self._responses:
            return ModelResponse(content="ok", finish_reason="stop")
        item = self._responses.pop(0)
        if isinstance(item, LLMError):
            raise item
        if isinstance(item, Exception):
            raise item
        if isinstance(item, ModelResponse):
            return item
        return ModelResponse.from_dict(item)
