"""knowledge-service Alembic 环境（独立迁移域：knowledge schema / 独立版本表）。"""

from __future__ import annotations

import os
import sys
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context  # type: ignore[attr-defined]

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, ROOT)

import reqradar.knowledge_svc.approval.models  # noqa: F401,E402
import reqradar.knowledge_svc.audit.models  # noqa: F401,E402
import reqradar.knowledge_svc.indexing.models  # noqa: F401,E402
import reqradar.knowledge_svc.knowledge.models  # noqa: F401,E402
import reqradar.knowledge_svc.wiki.models  # noqa: F401,E402
from reqradar.knowledge_svc.db.base import Base  # noqa: E402

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

database_url = os.environ.get("KNOWLEDGE_DATABASE_URL") or os.environ.get("DATABASE_URL")
if not database_url:
    database_url = "postgresql+psycopg_async://reqradar:reqradar_dev@localhost:5432/reqradar"
database_url = database_url.replace("+psycopg_async", "+psycopg").replace("+asyncpg", "+psycopg")
config.set_main_option("sqlalchemy.url", database_url)

target_metadata = Base.metadata


def _object_schema(obj):
    schema = getattr(obj, "schema", None)
    if schema:
        return schema
    table = getattr(obj, "table", None)
    if table is not None:
        return getattr(table, "schema", None)
    return None


def include_object(obj, name, type_, reflected, compare_to):
    """只比较/生成 knowledge schema 对象，忽略 public 业务表与 ag_catalog。"""
    if type_ == "table":
        return getattr(obj, "schema", None) == "knowledge"
    if type_ in ("index", "unique_constraint", "foreign_key_constraint", "check_constraint"):
        return _object_schema(obj) == "knowledge"
    if type_ == "sequence":
        return _object_schema(obj) == "knowledge"
    return True


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        version_table_schema="knowledge",
        include_schemas=True,
        include_object=include_object,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        connection.exec_driver_sql("CREATE SCHEMA IF NOT EXISTS knowledge")
        connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            version_table_schema="knowledge",
            include_schemas=True,
            include_object=include_object,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
