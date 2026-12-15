"""端到端测试 fixture。"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _set_e2e_env(monkeypatch):
    """设置 E2E 测试环境变量。"""
    monkeypatch.setenv("JWT_SECRET", "test-secret-key-for-testing")
    monkeypatch.setenv("INTERNAL_API_KEY", "test-internal-key")
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite://")


@pytest.fixture
def e2e_db_url(tmp_path):
    """E2E 测试专用 SQLite 数据库 URL。"""
    return "sqlite+aiosqlite:///%s" % (tmp_path / "e2e_test.db")


@pytest.fixture
def e2e_auth_token():
    """E2E 测试用 JWT token（mock）。"""
    return "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.test-token"


@pytest.fixture
def e2e_project_id():
    """E2E 测试用项目 ID。"""
    import uuid

    return str(uuid.uuid4())
