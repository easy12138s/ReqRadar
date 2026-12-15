"""集成测试 fixture。"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _set_test_env(monkeypatch):
    """设置测试环境变量。"""
    monkeypatch.setenv("JWT_SECRET", "test-secret-key-for-testing")
    monkeypatch.setenv("INTERNAL_API_KEY", "test-internal-key")
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite://")


@pytest.fixture
def integration_db_url(tmp_path):
    """集成测试专用 SQLite 数据库 URL。"""
    return "sqlite+aiosqlite:///%s" % (tmp_path / "integration_test.db")
