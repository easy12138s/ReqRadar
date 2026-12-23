"""ReqRadar 嵌入函数 — 统一调用共享 embedding 服务 `/embed` 契约。

P4 适配（替代旧 OpenAI/第三方 API 直连双轨）：
- 所有向量化调用统一走 `http://{EMBEDDING_HOST}:{EMBEDDING_PORT}/embed`
  （或 `EMBEDDING_SERVICE_URL` 完整地址），不再直连第三方 embeddings API；
- 配置与 knowledge-service 对齐：`EMBEDDING_PROFILE` / `EMBEDDING_PROFILE_VERSION` /
  `EMBEDDING_DIMENSION`（默认 1024，与共享 profile 一致）；
- 懒加载：构造不发起网络请求，首次 `__call__` 才创建 httpx 客户端；
- 响应维度校验 + 分块（服务端 MAX_EMBED_TEXTS=128）+ 连接错误重试；
- 暴露 `model` / `signature` 元数据供 chunks/code_modules 记录向量来源。

兼容旧调用：`ReqRadarEmbeddingFunction()(texts)` 返回 `list[list[float]]`。
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any

logger = logging.getLogger(__name__)

_EMBED_CALLS: Any = None
_EMBED_DURATION: Any = None
try:  # 可选指标：未安装 prometheus_client 时 no-op
    from prometheus_client import Counter, Histogram

    _EMBED_CALLS = Counter(
        "reqradar_embedding_client_calls_total",
        "ReqRadarEmbeddingFunction 调用共享 embedding 服务次数",
        ["status"],
    )
    _EMBED_DURATION = Histogram(
        "reqradar_embedding_client_duration_seconds",
        "ReqRadarEmbeddingFunction 调用耗时（秒）",
        buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
    )
except Exception:  # pragma: no cover
    pass

# 与服务端 infra/embedding/embedding_server.py MAX_EMBED_TEXTS 对齐
MAX_TEXTS_PER_REQUEST = 128
_MAX_RETRIES = 2
_RETRY_BASE_DELAY = 0.5
DEFAULT_DIMENSION = 1024


class EmbeddingServiceError(RuntimeError):
    """共享 embedding 服务不可用/响应异常/维度不符。"""


def _getenv(*keys: str, default: str = "") -> str:
    for key in keys:
        value = os.environ.get(key)
        if value is not None and value != "":
            return value
    return default


def resolve_embedding_base_url() -> str:
    explicit = _getenv("EMBEDDING_SERVICE_URL")
    if explicit:
        return explicit.rstrip("/")
    host = _getenv("EMBEDDING_HOST", default="localhost")
    port = _getenv("EMBEDDING_PORT", default="8001")
    return f"http://{host}:{port}".rstrip("/")


def current_embedding_signature() -> str:
    """当前进程配置对应的向量空间签名（chunks/code_modules 写入与检索共用）。"""
    profile = _getenv("EMBEDDING_PROFILE", default="knowledge_default")
    version = _getenv("EMBEDDING_PROFILE_VERSION", default="")
    dimension = int(_getenv("EMBEDDING_DIMENSION", default=str(DEFAULT_DIMENSION)))
    signature = f"{profile}:{dimension}"
    if version:
        signature += f"@{version}"
    return signature


class ReqRadarEmbeddingFunction:
    """调用共享 embedding 服务 `/embed` 的可调用封装（同步接口，供 ingestion/vector store 使用）。"""

    def __init__(
        self,
        base_url: str | None = None,
        profile: str | None = None,
        profile_version: str | None = None,
        dimension: int | None = None,
        timeout: float | None = None,
        client: Any | None = None,
        model: str | None = None,
    ) -> None:
        self.base_url = (base_url or resolve_embedding_base_url()).rstrip("/")
        self.profile = profile or _getenv("EMBEDDING_PROFILE", default="knowledge_default")
        self.profile_version = (
            profile_version
            if profile_version is not None
            else _getenv("EMBEDDING_PROFILE_VERSION", default="")
        )
        self.dimension = int(
            dimension
            if dimension is not None
            else _getenv("EMBEDDING_DIMENSION", default=str(DEFAULT_DIMENSION))
        )
        self.timeout = float(
            timeout if timeout is not None else _getenv("EMBEDDING_TIMEOUT", default="600")
        )
        # 延迟创建 httpx.Client（构造阶段不发起网络/不校验远端，修复懒加载失败）
        self._client = client
        self._owns_client = client is None
        self._model = model or (
            f"{self.profile}:{self.profile_version}" if self.profile_version else self.profile
        )
        self._signature = f"{self.profile}:{self.dimension}" + (
            f"@{self.profile_version}" if self.profile_version else ""
        )
        self._name = f"reqradar-embedding-{self.profile}"

    @property
    def model(self) -> str:
        """向量来源模型/Profile 标识（写入 embedding_model 列）。"""
        return self._model

    @property
    def signature(self) -> str:
        """向量空间签名（写入 embedding_signature 列，避免 profile 切换混用）。"""
        return self._signature

    def name(self) -> str:
        return self._name

    def _get_client(self):
        if self._client is None:
            import httpx

            self._client = httpx.Client(base_url=self.base_url, timeout=self.timeout)
            self._owns_client = True
        return self._client

    def close(self) -> None:
        if self._client is not None and self._owns_client:
            try:
                self._client.close()
            except Exception:  # noqa: BLE001
                pass
        self._client = None

    def __call__(self, input: list[str], **kwargs: Any) -> list[list[float]]:
        if not input:
            return []
        vectors: list[list[float]] = []
        for i in range(0, len(input), MAX_TEXTS_PER_REQUEST):
            batch = input[i : i + MAX_TEXTS_PER_REQUEST]
            vectors.extend(self._embed_chunk(batch))
        return vectors

    def embed(
        self,
        texts: list[str],
        prompt: str | None = None,
        prompt_name: str | None = None,
    ) -> list[list[float]]:
        """与 knowledge EmbeddingClient 对齐的便捷方法（可选 prompt 参数）。"""
        if not texts:
            return []
        payload_extra: dict[str, Any] = {}
        if prompt is not None:
            payload_extra["prompt"] = prompt
        if prompt_name is not None:
            payload_extra["prompt_name"] = prompt_name
        if not payload_extra:
            return self(texts)
        vectors: list[list[float]] = []
        for i in range(0, len(texts), MAX_TEXTS_PER_REQUEST):
            batch = texts[i : i + MAX_TEXTS_PER_REQUEST]
            vectors.extend(self._embed_chunk(batch, **payload_extra))
        return vectors

    def _embed_chunk(self, texts: list[str], **extra: Any) -> list[list[float]]:
        client = self._get_client()
        last_error: Exception | None = None
        started = time.perf_counter()
        for attempt in range(_MAX_RETRIES + 1):
            try:
                resp = client.post("/embed", json={"texts": texts, **extra})
                resp.raise_for_status()
                data = resp.json()
                embeddings = data.get("embeddings") if isinstance(data, dict) else None
                if not isinstance(embeddings, list) or len(embeddings) != len(texts):
                    raise EmbeddingServiceError(
                        f"embedding 服务响应数量不匹配: expected={len(texts)} "
                        f"actual={len(embeddings) if isinstance(embeddings, list) else 'invalid'}"
                    )
                response_dim = data.get("dimension")
                if response_dim is not None and int(response_dim) != self.dimension:
                    raise EmbeddingServiceError(
                        f"embedding 维度不匹配: expected={self.dimension} actual={response_dim}"
                    )
                for vec in embeddings:
                    if not isinstance(vec, list) or len(vec) != self.dimension:
                        raise EmbeddingServiceError(
                            f"embedding 向量维度不匹配: expected={self.dimension} "
                            f"actual={len(vec) if isinstance(vec, list) else 'invalid'}"
                        )
                if _EMBED_CALLS is not None:
                    _EMBED_CALLS.labels(status="ok").inc()
                if _EMBED_DURATION is not None:
                    _EMBED_DURATION.observe(time.perf_counter() - started)
                return [[float(x) for x in vec] for vec in embeddings]
            except EmbeddingServiceError:
                if _EMBED_CALLS is not None:
                    _EMBED_CALLS.labels(status="error").inc()
                if _EMBED_DURATION is not None:
                    _EMBED_DURATION.observe(time.perf_counter() - started)
                raise
            except Exception as exc:  # noqa: BLE001 - 网络/解析异常按可重试处理
                last_error = exc
                if attempt < _MAX_RETRIES:
                    delay = _RETRY_BASE_DELAY * (2**attempt)
                    logger.warning(
                        "embedding 服务调用失败 (attempt %d/%d): %s，%.1fs 后重试",
                        attempt + 1,
                        _MAX_RETRIES + 1,
                        exc,
                        delay,
                    )
                    time.sleep(delay)
        if _EMBED_CALLS is not None:
            _EMBED_CALLS.labels(status="error").inc()
        if _EMBED_DURATION is not None:
            _EMBED_DURATION.observe(time.perf_counter() - started)
        raise EmbeddingServiceError(
            f"embedding 服务调用失败，已重试 {_MAX_RETRIES + 1} 次: {last_error}"
        ) from last_error
