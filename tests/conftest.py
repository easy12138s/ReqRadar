"""共享测试 fixture。"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

# SQLite 测试库不支持 PostgreSQL TSVECTOR 类型；全量测试共享 metadata 时降级为 TEXT。
try:  # pragma: no cover - 仅测试基础设施兼容
    from sqlalchemy.dialects.postgresql import TSVECTOR
    from sqlalchemy.dialects.sqlite.base import SQLiteTypeCompiler

    if not hasattr(SQLiteTypeCompiler, "visit_TSVECTOR"):
        SQLiteTypeCompiler.visit_TSVECTOR = lambda self, type_, **kw: "TEXT"  # type: ignore[attr-defined]
except Exception:  # noqa: BLE001
    pass

REAL_LLM_ENV_VARS = (
    "LLM_API_KEY",
    "LLM_BASE_URL",
    "LLM_MODEL",
    "EMBEDDING_API_KEY",
    "EMBEDDING_API_BASE",
    "EMBEDDING__API_KEY",
    "EMBEDDING__API_BASE",
    "EMBEDDING__MODEL",
    "EMBEDDING__DIMENSIONS",
    "EMBEDDING__PROVIDER",
    "REQRADAR_EMBEDDING__API_KEY",
    "REQRADAR_EMBEDDING__API_BASE",
    "REQRADAR_EMBEDDING__MODEL",
    "REQRADAR_EMBEDDING__DIMENSIONS",
    "REQRADAR_EMBEDDING__PROVIDER",
    "EMBEDDING_SERVICE_URL",
    "EMBEDDING_HOST",
    "EMBEDDING_PORT",
    "EMBEDDING_PROFILE",
    "EMBEDDING_PROFILE_VERSION",
    "EMBEDDING_DIMENSION",
    "EMBEDDING_TIMEOUT",
)


@pytest.fixture(autouse=True)
def _isolate_real_llm_environment(monkeypatch):
    """默认测试禁止访问真实 LLM/Embedding API 的环境变量泄漏。"""
    for key in REAL_LLM_ENV_VARS:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def scripted_llm_client():
    """共享的确定性 ScriptedLLMClient，接口与 LiteLLMClient 一致。"""
    from tests.mock_llm import ScriptedLLMClient

    return ScriptedLLMClient()


@pytest.fixture
async def runtime_pg(tmp_path):
    """独立 SQLite 文件 + 真实 ORM 的运行时持久化工厂。"""
    from sqlalchemy import create_engine as create_sync_engine
    from sqlalchemy.orm import sessionmaker

    import reqradar.kernel.models  # noqa: F401 — 注册全部 ORM 表
    import reqradar.cognitive_rt.domain.models  # noqa: F401 — 注册 v1.3 领域表
    from reqradar.kernel.database import Base, create_engine, create_session_factory

    db_path = tmp_path / "runtime.db"
    async_url = f"sqlite+aiosqlite:///{db_path}"
    engine = create_engine(async_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    sync_engine = create_sync_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
    )
    sync_factory = sessionmaker(bind=sync_engine, expire_on_commit=False)
    yield {
        "async_factory": create_session_factory(engine),
        "sync_factory": sync_factory,
        "engine": engine,
    }
    await engine.dispose()
    sync_engine.dispose()


@pytest.fixture
def seed_project():
    """写入一个 Project 行，返回合法 UUID 字符串。"""
    from uuid import UUID, uuid4

    async def _seed(async_factory, name: str | None = None) -> str:
        from reqradar.kernel.models import Project

        project_id = str(uuid4())
        async with async_factory() as session:
            session.add(
                Project(
                    id=UUID(project_id),
                    name=name or f"proj-{uuid4().hex[:8]}",
                    source_type="empty",
                    status="ready",
                )
            )
            await session.commit()
        return project_id

    return _seed


@pytest.fixture
def completed_runtime_agent():
    """构造一个已完成 3 步、含 ev-001 证据与七维 sufficient 的 Agent。"""
    from reqradar.cognitive_rt.cognition.analysis_agent import AnalysisAgent
    from reqradar.cognitive_rt.cognition.dimension import DEFAULT_DIMENSIONS
    from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT

    agent = AnalysisAgent(
        requirement_text=DEFAULT_REQUIREMENT_TEXT,
        project_id="project-001",
        user_id="user-001",
        depth="quick",
    )
    agent.step_count = 3
    agent.tool_call_history.append(
        {
            "step": 1,
            "tool": "read_file",
            "parameters": {"path": "auth.py"},
            "result_summary": "auth.py content",
        }
    )
    agent.record_evidence(
        type="code",
        source="auth.py",
        content="auth.py 中的 login 流程需要加入邮箱登录校验与连续失败次数限制",
        confidence="high",
        dimensions=["impact", "evidence"],
    )
    for dimension in DEFAULT_DIMENSIONS:
        agent.dimension_tracker.mark_sufficient(dimension)
    return agent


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
