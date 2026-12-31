"""V2_P22 主库迁移与 knowledge 迁移 head 检查。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

ROOT = Path(__file__).resolve().parents[3]


def _load(rel: str):
    path = ROOT / rel
    spec = importlib.util.spec_from_file_location("migration_mod", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


NEW_TABLES = {
    "conversation",
    "message",
    "session_input",
    "run",
    "run_input_snapshot",
    "run_checkpoint",
    "run_result",
    "tool_execution",
    "artifact",
    "artifact_revision",
    "quality_check",
    "quality_override",
    "finalization",
    "finalization_stage",
    "notification",
    "idempotency_key",
    "analysis_audit_log",
    "project_cognition_version",
}


def test_main_migration_upgrade_and_downgrade(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE agent (id INTEGER PRIMARY KEY, key VARCHAR(64), role VARCHAR(64), system_prompt TEXT)"))
        conn.execute(sa.text("INSERT INTO agent (id, key, role, system_prompt) VALUES (1, 'default', 'requirement_analysis', 'p')"))
        conn.execute(sa.text("CREATE TABLE cognitive_sessions (session_id VARCHAR(36) PRIMARY KEY, project_id VARCHAR(36), user_id VARCHAR(36), status VARCHAR(20), config TEXT, state TEXT, error_message TEXT, error_type VARCHAR(100), last_checkpoint_version INTEGER, total_reasoning_steps INTEGER, total_tool_calls INTEGER, status_history TEXT, created_at DATETIME, updated_at DATETIME, started_at DATETIME, finished_at DATETIME)"))
        conn.execute(sa.text("CREATE TABLE runtime_wiki_entries (id VARCHAR(36) PRIMARY KEY, wiki_id VARCHAR(36), section VARCHAR(128), key VARCHAR(256), content TEXT, tags TEXT, source_refs TEXT, confidence FLOAT, status VARCHAR(20), created_at DATETIME, updated_at DATETIME)"))
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            _load("alembic/versions/V2_P22_analysis_refactor_domain.py").upgrade()
    insp = sa.inspect(engine)
    tables = set(insp.get_table_names())
    assert NEW_TABLES <= tables
    agent_cols = {c["name"] for c in insp.get_columns("agent")}
    assert "model_role" in agent_cols
    sess_cols = {c["name"] for c in insp.get_columns("cognitive_sessions")}
    assert {"title", "source_session_id", "initial_cognition_version"} <= sess_cols
    wiki_cols = {c["name"] for c in insp.get_columns("runtime_wiki_entries")}
    assert {"memory_type", "expires_at", "conflicts_with", "supersedes"} <= wiki_cols
    with engine.begin() as conn:
        row = conn.execute(sa.text("SELECT role, model_role FROM agent WHERE id = 1")).one()
        assert row[0] == "primary_analysis" and row[1] == "primary"
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            _load("alembic/versions/V2_P22_analysis_refactor_domain.py").downgrade()
    assert not (NEW_TABLES & set(sa.inspect(engine).get_table_names()))
    engine.dispose()


def test_p24_drops_deprecated_dimension_results_with_downgrade(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'p24.db'}")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE cognitive_sessions (session_id VARCHAR(36) PRIMARY KEY)"))
        conn.execute(
            sa.text(
                "CREATE TABLE dimension_results (id VARCHAR(36) PRIMARY KEY, "
                "session_id VARCHAR(36) NOT NULL, dimension_id VARCHAR(32) NOT NULL)"
            )
        )
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            _load("alembic/versions/V2_P24_drop_dimension_results.py").upgrade()
    assert "dimension_results" not in set(sa.inspect(engine).get_table_names())
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            _load("alembic/versions/V2_P24_drop_dimension_results.py").downgrade()
    assert "dimension_results" in set(sa.inspect(engine).get_table_names())
    engine.dispose()


def test_knowledge_migration_declares_expected_revision_and_tables():
    module = _load("services/knowledge/alembic/versions/m2a3b4c5d6e7_analysis_wiki_nomination.py")
    assert module.revision == "m2a3b4c5d6e7"
    assert module.down_revision == "l0a1b2c3d4e6"
    source = (ROOT / "services/knowledge/alembic/versions/m2a3b4c5d6e7_analysis_wiki_nomination.py").read_text(encoding="utf-8")
    for table in (
        "project_wiki_entry",
        "project_wiki_revision",
        "knowledge_nomination",
        "knowledge_nomination_source",
        "knowledge_nomination_duplicate",
        "knowledge_consumption",
    ):
        assert f'"{table}"' in source
    assert "embedding" not in source.lower()
