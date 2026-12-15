"""共享测试 fixture。"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.fixture(autouse=True)
def _isolate_real_llm_environment(monkeypatch):
    """默认测试禁止访问真实 LLM/Embedding API 的环境变量泄漏。"""
    for key in (
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_MODEL",
        "EMBEDDING_API_KEY",
        "EMBEDDING_API_BASE",
        "REQRADAR_EMBEDDING__API_KEY",
        "REQRADAR_EMBEDDING__API_BASE",
        "REQRADAR_EMBEDDING__MODEL",
        "REQRADAR_EMBEDDING__PROVIDER",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def scripted_llm_client():
    """共享的确定性 ScriptedLLMClient，接口与 LiteLLMClient 一致。"""
    from tests.mock_llm import ScriptedLLMClient

    return ScriptedLLMClient()


@pytest.fixture
def tmp_db_url(tmp_path):
    """临时 SQLite 数据库 URL。"""
    return "sqlite+aiosqlite:///%s" % (tmp_path / "test.db")


@pytest.fixture
def mock_llm_client():
    """Mock LLM 客户端。"""
    client = AsyncMock()
    client.complete = AsyncMock(return_value="Mock LLM response")
    client.complete_structured = AsyncMock(return_value={"result": "mock"})
    client.complete_with_tools = AsyncMock(
        return_value={"choices": [{"message": {"content": "mock"}}]}
    )
    client.supports_tool_calling = AsyncMock(return_value=True)
    client.estimate_tokens = MagicMock(return_value=100)
    return client


@pytest.fixture
def mock_redis():
    """Mock Redis 客户端。"""
    redis = AsyncMock()
    redis.ping = AsyncMock(return_value=True)
    redis.xadd = AsyncMock(return_value="1-0")
    redis.xread = AsyncMock(return_value=[])
    redis.close = AsyncMock()
    return redis


@pytest.fixture
def mock_minio():
    """Mock MinIO/S3 客户端。"""
    s3_client = AsyncMock()
    s3_client.upload = AsyncMock(return_value="mock-object-key")
    s3_client.download = AsyncMock(return_value=b"mock file content")
    s3_client.exists = AsyncMock(return_value=True)
    s3_client.delete = AsyncMock(return_value=True)
    s3_client.list_objects = AsyncMock(return_value=[])
    return s3_client


@pytest.fixture
def env_jwt_secret(monkeypatch):
    """设置 JWT_SECRET 环境变量。"""
    monkeypatch.setenv("JWT_SECRET", "test-secret-key-for-testing")


@pytest.fixture
def env_internal_key(monkeypatch):
    """设置 INTERNAL_API_KEY 环境变量。"""
    monkeypatch.setenv("INTERNAL_API_KEY", "test-internal-key")
