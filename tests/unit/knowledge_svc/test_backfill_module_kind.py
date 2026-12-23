"""T1.1 ModuleProfile module_kind 回填脚本单元测试。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scripts import backfill_module_kind as backfill


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _FakeSession:
    def __init__(self, rows):
        self._rows = rows
        self.flushed = 0
        self.committed = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def execute(self, stmt):
        rows = self._rows
        self._rows = []
        return _Result(rows)

    async def flush(self):
        self.flushed += 1

    async def commit(self):
        self.committed += 1


class _FakeFactory:
    def __init__(self, rows):
        self._rows = rows
        self.sessions: list[_FakeSession] = []

    def __call__(self):
        session = _FakeSession(self._rows)
        self._rows = []
        self.sessions.append(session)
        return session


def _node(name="api", tags=None, source=None, props=None):
    return SimpleNamespace(
        id=uuid.uuid4(),
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        type="ModuleProfile",
        tags=tags if tags is not None else ["module_profile", "rebuild"],
        source=source if source is not None else {"source_ref": "profile:rebuild"},
        properties=props if props is not None else {"module_name": name, "responsibility": "接口"},
        version=1,
    )


@pytest.mark.asyncio
async def test_backfill_updates_module_kind_source_and_revision(monkeypatch):
    node = _node()
    factory = _FakeFactory([node])
    revision_mock = AsyncMock()
    monkeypatch.setattr(backfill, "record_revisions_bulk", revision_mock)

    stats = await backfill.backfill_module_kind(factory, batch_size=500)

    assert stats["processed"] == 1
    assert stats["updated"] == 1
    assert stats["batches"] == 1
    assert node.properties["module_kind"] == "code_directory"
    assert node.source["generated_by"] == "profile_scan"
    assert node.version == 2
    revision_mock.assert_awaited_once()
    kwargs = revision_mock.call_args.kwargs
    assert kwargs["action"] == "update"
    assert kwargs["actor"] == "system:backfill_module_kind"


@pytest.mark.asyncio
async def test_backfill_keeps_existing_generated_by(monkeypatch):
    node = _node(name="auth", source={"source_ref": "profile:rebuild", "generated_by": "custom"})
    factory = _FakeFactory([node])
    monkeypatch.setattr(backfill, "record_revisions_bulk", AsyncMock())

    await backfill.backfill_module_kind(factory)

    assert node.source["generated_by"] == "custom"
    assert node.properties["module_kind"] == "code_directory"


@pytest.mark.asyncio
async def test_backfill_dry_run_does_not_mutate(monkeypatch):
    node = _node()
    factory = _FakeFactory([node])
    revision_mock = AsyncMock()
    monkeypatch.setattr(backfill, "record_revisions_bulk", revision_mock)

    stats = await backfill.backfill_module_kind(factory, dry_run=True)

    assert stats["processed"] == 1
    assert stats["updated"] == 1
    assert stats["dry_run"] is True
    assert "module_kind" not in node.properties
    assert node.version == 1
    revision_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_backfill_noop_when_no_matching_nodes(monkeypatch):
    factory = _FakeFactory([])
    revision_mock = AsyncMock()
    monkeypatch.setattr(backfill, "record_revisions_bulk", revision_mock)

    stats = await backfill.backfill_module_kind(factory)

    assert stats["processed"] == 0
    assert stats["updated"] == 0
    assert stats["batches"] == 0
    revision_mock.assert_not_awaited()


def test_normalize_dsn_variants():
    assert backfill._normalize_dsn("postgresql://u:p@h/db").startswith(
        "postgresql+psycopg_async://"
    )
    assert backfill._normalize_dsn("postgresql+psycopg://u:p@h/db").startswith(
        "postgresql+psycopg_async://"
    )
    assert backfill._normalize_dsn("postgresql+asyncpg://u:p@h/db").startswith(
        "postgresql+psycopg_async://"
    )
