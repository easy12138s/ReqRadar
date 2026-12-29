"""查询向量缓存与 single-flight 合并单元测试（跨项目全局搜索优化）。"""

from __future__ import annotations

import asyncio
import gc
from unittest.mock import AsyncMock

import pytest

from reqradar.knowledge_svc.embedding.client import EmbeddingClient, EmbeddingError


@pytest.mark.asyncio
async def test_embed_one_coalesces_concurrent_identical_queries(monkeypatch):
    monkeypatch.setenv("EMBEDDING_QUERY_CACHE_TTL_SECONDS", "60")
    monkeypatch.delenv("EMBEDDING_MAX_CONCURRENCY", raising=False)
    client = EmbeddingClient(base_url="http://embedding.test", dimension=3)

    async def slow_embed(texts, prompt=None, prompt_name=None):
        await asyncio.sleep(0.05)
        return [[1.0, 2.0, 3.0] for _ in texts]

    client.embed = AsyncMock(side_effect=slow_embed)  # type: ignore[method-assign]
    results = await asyncio.gather(
        *(client.embed_one("医保", prompt_name="query") for _ in range(6))
    )
    assert results == [[1.0, 2.0, 3.0]] * 6
    assert client.embed.await_count == 1

    # 缓存命中：再次查询不重复调用 embedding
    cached = await client.embed_one("医保", prompt_name="query")
    assert cached == [1.0, 2.0, 3.0]
    assert client.embed.await_count == 1

    # 不同 prompt_name 使用不同缓存 key
    await client.embed_one("医保")
    assert client.embed.await_count == 2


@pytest.mark.asyncio
async def test_embed_one_cache_can_be_disabled(monkeypatch):
    monkeypatch.setenv("EMBEDDING_QUERY_CACHE_TTL_SECONDS", "0")
    client = EmbeddingClient(base_url="http://embedding.test", dimension=3)
    client.embed = AsyncMock(return_value=[[0.5, 0.5, 0.5]])  # type: ignore[method-assign]
    await client.embed_one("医保", prompt_name="query")
    await client.embed_one("医保", prompt_name="query")
    assert client.embed.await_count == 2
    await client.close()


@pytest.mark.asyncio
async def test_embed_one_failure_not_cached_and_inflight_cleared(monkeypatch):
    monkeypatch.setenv("EMBEDDING_QUERY_CACHE_TTL_SECONDS", "60")
    client = EmbeddingClient(base_url="http://embedding.test", dimension=3)
    client.embed = AsyncMock(side_effect=EmbeddingError("boom"))  # type: ignore[method-assign]
    with pytest.raises(EmbeddingError):
        await client.embed_one("医保", prompt_name="query")
    assert client._query_inflight == {}
    assert ("医保", None, "query") not in client._query_cache

    client.embed = AsyncMock(return_value=[[0.1, 0.2, 0.3]])  # type: ignore[method-assign]
    assert await client.embed_one("医保", prompt_name="query") == [0.1, 0.2, 0.3]
    assert client.embed.await_count == 1
    await client.close()


@pytest.mark.asyncio
async def test_embed_one_caller_cancel_consumes_background_failure(monkeypatch):
    monkeypatch.setenv("EMBEDDING_QUERY_CACHE_TTL_SECONDS", "60")
    client = EmbeddingClient(base_url="http://embedding.test", dimension=3)
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocked_embed(texts, prompt=None, prompt_name=None):
        started.set()
        await release.wait()
        raise EmbeddingError("late failure")

    client.embed = AsyncMock(side_effect=blocked_embed)  # type: ignore[method-assign]
    loop = asyncio.get_running_loop()
    unhandled: list[dict] = []
    old_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: unhandled.append(context))
    try:
        caller = asyncio.create_task(client.embed_one("取消查询", prompt_name="query"))
        await started.wait()
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        release.set()
        await asyncio.sleep(0.05)
        gc.collect()
        await asyncio.sleep(0)
        assert client._query_inflight == {}
        assert unhandled == []
    finally:
        loop.set_exception_handler(old_handler)
        await client.close()


@pytest.mark.asyncio
async def test_embed_one_cache_ttl_expiry(monkeypatch):
    monkeypatch.setenv("EMBEDDING_QUERY_CACHE_TTL_SECONDS", "0.05")
    client = EmbeddingClient(base_url="http://embedding.test", dimension=3)
    client.embed = AsyncMock(return_value=[[1.0, 2.0, 3.0]])  # type: ignore[method-assign]
    await client.embed_one("医保")
    await client.embed_one("医保")
    assert client.embed.await_count == 1
    await asyncio.sleep(0.08)
    await client.embed_one("医保")
    assert client.embed.await_count == 2
    await client.close()


@pytest.mark.asyncio
async def test_embed_one_cache_evicts_oldest_after_max_entries(monkeypatch):
    monkeypatch.setenv("EMBEDDING_QUERY_CACHE_TTL_SECONDS", "60")
    monkeypatch.setenv("EMBEDDING_QUERY_CACHE_MAX_ENTRIES", "2")
    client = EmbeddingClient(base_url="http://embedding.test", dimension=3)
    client.embed = AsyncMock(return_value=[[1.0, 2.0, 3.0]])  # type: ignore[method-assign]
    await client.embed_one("a")
    await client.embed_one("b")
    await client.embed_one("c")
    assert len(client._query_cache) == 2
    assert ("a", None, None) not in client._query_cache
    assert ("b", None, None) in client._query_cache
    assert ("c", None, None) in client._query_cache
    await client.close()


@pytest.mark.asyncio
async def test_close_clears_query_cache_and_cancels_inflight(monkeypatch):
    monkeypatch.setenv("EMBEDDING_QUERY_CACHE_TTL_SECONDS", "60")
    client = EmbeddingClient(base_url="http://embedding.test", dimension=3)
    started = asyncio.Event()

    async def never_finishes(texts, prompt=None, prompt_name=None):
        started.set()
        await asyncio.Event().wait()

    client.embed = AsyncMock(side_effect=never_finishes)  # type: ignore[method-assign]
    caller = asyncio.create_task(client.embed_one("pending", prompt_name="query"))
    await started.wait()
    await client.close()
    assert client._query_inflight == {}
    assert client._query_cache == {}
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
