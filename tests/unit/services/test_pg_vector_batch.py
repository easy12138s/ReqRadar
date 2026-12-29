"""PG 向量批量写入/清理测试（避免逐行 N+1 UPDATE）。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from services.ingestion.app import _apply_pg_vectors, _clear_pg_vectors


def _request() -> SimpleNamespace:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(is_postgres=True)))


@pytest.mark.asyncio
async def test_apply_pg_vectors_uses_batched_update():
    session = AsyncMock()
    ids = [str(uuid.uuid4()) for _ in range(3)]
    await _apply_pg_vectors(
        session,
        _request(),
        "chunks",
        {row_id: [0.1, 0.2] for row_id in ids},
    )
    assert session.execute.await_count == 1
    params = session.execute.await_args.args[1]
    assert len(params["ids"]) == 3
    assert len(params["vecs"]) == 3
    sql = str(session.execute.await_args.args[0])
    assert "unnest" in sql


@pytest.mark.asyncio
async def test_clear_pg_vectors_uses_single_update():
    session = AsyncMock()
    ids = {uuid.uuid4(), uuid.uuid4()}
    await _clear_pg_vectors(session, _request(), "code_modules", ids)
    assert session.execute.await_count == 1
    assert session.execute.await_args.args[1]["ids"] == list(ids)
