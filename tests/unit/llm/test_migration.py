"""V2_P21 LLM 执行平台迁移测试（SQLite 实际执行 + PostgreSQL 触发器 SQL 断言）。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def _load_migration():
    path = (
        Path(__file__).resolve().parents[3]
        / "alembic"
        / "versions"
        / "V2_P21_llm_execution_platform.py"
    )
    spec = importlib.util.spec_from_file_location("v2_p21_migration", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


NEW_TABLES = {
    "llm_provider",
    "llm_model",
    "llm_pricing_snapshot",
    "agent",
    "agent_profile",
    "config_version",
    "analysis_run_record",
    "llm_call_record",
    "execution_snapshot",
}


def test_migration_upgrade_and_downgrade(tmp_path):
    db_path = tmp_path / "mig.db"
    engine = sa.create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE TABLE llm_call_logs (id INTEGER PRIMARY KEY, task_id INTEGER, "
                "caller VARCHAR(100) NOT NULL, model VARCHAR(100) NOT NULL, "
                "method VARCHAR(50) NOT NULL, prompt_chars INTEGER NOT NULL DEFAULT 0, "
                "completion_chars INTEGER NOT NULL DEFAULT 0, prompt_tokens INTEGER, "
                "completion_tokens INTEGER, total_tokens INTEGER, duration_ms INTEGER NOT NULL DEFAULT 0, "
                "success BOOLEAN NOT NULL DEFAULT true, tool_calls_count INTEGER NOT NULL DEFAULT 0, "
                "tool_names TEXT NOT NULL DEFAULT '', error_message TEXT, created_at DATETIME)"
            )
        )
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            _load_migration().upgrade()
    inspector = sa.inspect(engine)
    tables = set(inspector.get_table_names())
    assert "llm_call_logs" not in tables
    assert NEW_TABLES.issubset(tables)

    provider_cols = {c["name"] for c in inspector.get_columns("llm_provider")}
    assert {"credentials_encrypted", "headers_encrypted", "proxy_encrypted", "delete_state", "enabled"} <= provider_cols
    model_cols = {c["name"] for c in inspector.get_columns("llm_model")}
    assert "pricing_json" not in model_cols
    run_cols = {c["name"] for c in inspector.get_columns("analysis_run_record")}
    assert {"run_snapshot_id", "task_type", "project_id", "session_id", "cost_total"} <= run_cols
    assert "run_type" not in run_cols
    call_cols = {c["name"] for c in inspector.get_columns("llm_call_record")}
    assert {"call_snapshot_id", "retry_of_call_id", "fallback_of_call_id", "total_cost"} <= call_cols
    snap_cols = {c["name"] for c in inspector.get_columns("execution_snapshot")}
    assert {"snapshot_id", "snapshot_type", "model_config_hash", "config_resolution_trace"} <= snap_cols
    agent_cols = {c["name"] for c in inspector.get_columns("agent")}
    assert {"key", "version", "deleted_at", "enabled"} <= agent_cols
    assert any(idx["name"] == "ix_llm_call_record_run_id" for idx in inspector.get_indexes("llm_call_record"))
    assert any(idx["name"] == "ix_llm_call_record_created_at" for idx in inspector.get_indexes("llm_call_record"))
    assert any(idx["name"] == "ix_llm_call_record_provider_model" for idx in inspector.get_indexes("llm_call_record"))
    assert any(idx["name"] == "ix_analysis_run_project_created" for idx in inspector.get_indexes("analysis_run_record"))
    assert any(idx["name"] == "ix_analysis_run_session_id" for idx in inspector.get_indexes("analysis_run_record"))
    assert any(idx["name"] == "ix_execution_snapshot_run_id" for idx in inspector.get_indexes("execution_snapshot"))
    assert any(idx["name"] == "ix_execution_snapshot_call_id" for idx in inspector.get_indexes("execution_snapshot"))

    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            _load_migration().downgrade()
    inspector = sa.inspect(engine)
    tables = set(inspector.get_table_names())
    assert "llm_call_logs" in tables
    assert not NEW_TABLES & tables
    engine.dispose()


def test_postgresql_append_only_triggers_emitted():
    module = _load_migration()
    executed: list[str] = []

    class FakeDialect:
        name = "postgresql"

    class FakeBind:
        dialect = FakeDialect()

    class FakeOp:
        def get_bind(self):
            return FakeBind()

        def execute(self, sql, *args, **kwargs):
            executed.append(str(sql))

        def __getattr__(self, name):
            def _noop(*args, **kwargs):
                return None

            return _noop

    module.op = FakeOp()
    module.upgrade()
    joined = "\n".join(executed)
    assert "reqradar_llm_reject_mutation" in joined
    assert "trg_llm_call_record_append_only" in joined
    assert "trg_execution_snapshot_append_only" in joined
    assert "BEFORE UPDATE OR DELETE ON llm_call_record" in joined
    assert "BEFORE UPDATE OR DELETE ON execution_snapshot" in joined
