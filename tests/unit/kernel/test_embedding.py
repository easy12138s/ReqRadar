"""共享 embedding 服务客户端（ReqRadarEmbeddingFunction）单元测试。"""

from __future__ import annotations

import pytest

from reqradar.kernel.embedding import (
    EmbeddingServiceError,
    ReqRadarEmbeddingFunction,
    resolve_embedding_base_url,
)


class FakeResponse:
    def __init__(self, data, status_code=200):
        self._data = data
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._data


class FakeClient:
    def __init__(self, dimension=4, fail_times=0):
        self.dimension = dimension
        self.fail_times = fail_times
        self.requests: list[dict] = []

    def post(self, path, json=None):
        self.requests.append({"path": path, "json": json})
        if self.fail_times > 0:
            self.fail_times -= 1
            raise ConnectionError("boom")
        texts = json.get("texts") or []
        return FakeResponse(
            {
                "embeddings": [
                    [1.0 if i == idx % self.dimension else 0.0 for i in range(self.dimension)]
                    for idx in range(len(texts))
                ],
                "dimension": self.dimension,
            }
        )

    def close(self):
        return None


def test_lazy_init_without_env_does_not_raise(monkeypatch):
    monkeypatch.delenv("EMBEDDING_SERVICE_URL", raising=False)
    monkeypatch.delenv("EMBEDDING_HOST", raising=False)
    monkeypatch.delenv("EMBEDDING_PORT", raising=False)
    fn = ReqRadarEmbeddingFunction()
    assert fn.base_url == "http://localhost:8001"
    assert fn.dimension == 1024
    assert fn.profile == "knowledge_default"
    assert "knowledge_default" in fn.model
    assert "1024" in fn.signature
    assert fn._client is None


def test_env_resolution(monkeypatch):
    monkeypatch.setenv("EMBEDDING_HOST", "embedding")
    monkeypatch.setenv("EMBEDDING_PORT", "9001")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "8")
    monkeypatch.setenv("EMBEDDING_PROFILE", "p1")
    monkeypatch.setenv("EMBEDDING_PROFILE_VERSION", "v2")
    fn = ReqRadarEmbeddingFunction()
    assert fn.base_url == "http://embedding:9001"
    assert fn.dimension == 8
    assert fn.model == "p1:v2"
    assert fn.signature == "p1:8@v2"
    monkeypatch.setenv("EMBEDDING_SERVICE_URL", "http://custom:1234/")
    assert resolve_embedding_base_url() == "http://custom:1234"


def test_call_uses_embed_contract_and_validates_dimension():
    client = FakeClient(dimension=4)
    fn = ReqRadarEmbeddingFunction(dimension=4, client=client)
    vectors = fn(["alpha", "beta"])
    assert len(vectors) == 2
    assert all(len(v) == 4 for v in vectors)
    assert client.requests[0]["path"] == "/embed"
    assert client.requests[0]["json"] == {"texts": ["alpha", "beta"]}
    assert fn.embed(["alpha"], prompt_name="query")[0][0] == 1.0
    assert client.requests[1]["json"]["prompt_name"] == "query"


def test_dimension_mismatch_raises():
    client = FakeClient(dimension=4)
    fn = ReqRadarEmbeddingFunction(dimension=8, client=client)
    with pytest.raises(EmbeddingServiceError):
        fn(["alpha"])


def test_chunking_and_retry():
    from reqradar.kernel import embedding as embedding_mod

    client = FakeClient(dimension=4, fail_times=1)
    fn = ReqRadarEmbeddingFunction(dimension=4, client=client)
    monkey_time = embedding_mod.time
    original_sleep = monkey_time.sleep
    monkey_time.sleep = lambda _: None
    try:
        vectors = fn(["a"] * (embedding_mod.MAX_TEXTS_PER_REQUEST + 1))
    finally:
        monkey_time.sleep = original_sleep
    assert len(vectors) == embedding_mod.MAX_TEXTS_PER_REQUEST + 1
    # 第一次失败重试 + 两个分块请求
    assert len(client.requests) == 3
