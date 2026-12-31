"""旧分析数据盘点/备份/清理脚本（幂等，可重复执行，不删除 v1.3 新分析域数据）。

v1.3 复用 cognitive_sessions/evidence_records/runtime_wiki* 表，因此仅清理
“没有 v1.3 conversation 关联”的旧 Session 及其附属数据；新表 run/artifact/
conversation/finalization/notification 等绝不触碰。

用法:
  python scripts/cleanup_legacy_analysis.py --database-url sqlite:///reqradar_dev.db --dry-run
  python scripts/cleanup_legacy_analysis.py --database-url sqlite:///reqradar_dev.db --execute --backup-dir backups/
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

# 旧分析域表（仅这些表允许清理；新分析域表绝不触碰）
LEGACY_TABLES = (
    "dimension_results",
    "output_tasks",
    "checkpoints",
    "events",
    "evidence_records",
    "runtime_wiki_revisions",
    "runtime_wiki_entries",
    "runtime_wikis",
    "cognitive_sessions",
)
PROTECTED_REFERENCE_TABLES = (
    "knowledge_outbox",
    "project_cognition_version",
    "conversation",
    "run",
    "artifact",
)


def _connect(url: str) -> sqlite3.Connection:
    path = url.replace("sqlite:///", "").replace("sqlite://", "")
    if not path or path.startswith("postgresql"):
        raise SystemExit("此脚本面向 SQLite 开发库副本；PostgreSQL 请使用 pg_dump + 等价 DELETE SQL")
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return con


def _existing_tables(con: sqlite3.Connection) -> set[str]:
    return {r[0] for r in con.execute("select name from sqlite_master where type='table'")}


def _columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in con.execute(f"pragma table_info({table})")}


def _legacy_session_ids(con: sqlite3.Connection, tables: set[str]) -> list[str]:
    """无 v1.3 conversation 关联的 cognitive_sessions 视为旧会话。"""
    if "cognitive_sessions" not in tables:
        return []
    if "conversation" in tables and "session_id" in _columns(con, "conversation"):
        rows = con.execute(
            "select session_id from cognitive_sessions "
            "where session_id not in (select session_id from conversation where session_id is not null)"
        ).fetchall()
    else:
        rows = con.execute("select session_id from cognitive_sessions").fetchall()
    return [str(r[0]) for r in rows]


def _counts(con: sqlite3.Connection, tables: set[str]) -> dict[str, int]:
    return {t: con.execute(f"select count(*) from {t}").fetchone()[0] for t in LEGACY_TABLES if t in tables}


def _reference_audit(con: sqlite3.Connection, tables: set[str]) -> dict:
    audit: dict = {"knowledge_outbox_session_refs": 0, "protected_tables": {}}
    if "knowledge_outbox" in tables and "session_id" in _columns(con, "knowledge_outbox"):
        audit["knowledge_outbox_session_refs"] = con.execute(
            "select count(*) from knowledge_outbox where session_id is not null"
        ).fetchone()[0]
    for t in PROTECTED_REFERENCE_TABLES:
        if t in tables:
            audit["protected_tables"][t] = con.execute(f"select count(*) from {t}").fetchone()[0]
    return audit


def _backup(con: sqlite3.Connection, tables: set[str], backup_dir: Path) -> str:
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"legacy_analysis_backup_{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
    payload = {}
    for t in LEGACY_TABLES:
        if t in tables:
            rows = [dict(r) for r in con.execute(f"select * from {t}")]
            payload[t] = rows
    target.write_text(json.dumps(payload, ensure_ascii=False, default=str, indent=2), encoding="utf-8")
    return str(target)


def _delete_by_column(con: sqlite3.Connection, table: str, column: str, ids: list[str]) -> None:
    if not ids:
        return
    placeholders = ",".join("?" for _ in ids)
    con.execute(f"delete from {table} where {column} in ({placeholders})", ids)


def cleanup(
    database_url: str,
    *,
    execute: bool = False,
    backup_dir: str | None = None,
    vacuum_sqlite: bool = False,
    include_dimensions: bool = True,
) -> dict:
    con = _connect(database_url)
    try:
        tables = _existing_tables(con)
        before = _counts(con, tables)
        refs = _reference_audit(con, tables)
        legacy_sessions = _legacy_session_ids(con, tables)
        backup_path = None
        if execute:
            if backup_dir:
                backup_path = _backup(con, tables, Path(backup_dir))
            if not legacy_sessions and "cognitive_sessions" in tables:
                pass
            # 仅删除旧会话附属数据；旧独立表（无会话归属）整表清理
            if "dimension_results" in tables and include_dimensions:
                con.execute("delete from dimension_results")
            for table in ("events", "checkpoints"):
                if table in tables:
                    con.execute(f"delete from {table}")
            if "evidence_records" in tables:
                _delete_by_column(con, "evidence_records", "session_id", legacy_sessions)
                # 清理孤立旧证据行（属于已不存在会话的遗留数据）
                if "cognitive_sessions" in tables:
                    con.execute(
                        "delete from evidence_records where session_id not in "
                        "(select session_id from cognitive_sessions)"
                    )
            if "runtime_wikis" in tables and legacy_sessions:
                placeholders = ",".join("?" for _ in legacy_sessions)
                wiki_ids = [
                    str(r[0])
                    for r in con.execute(
                        f"select id from runtime_wikis where session_id in ({placeholders})",
                        legacy_sessions,
                    ).fetchall()
                ]
                if wiki_ids:
                    _delete_by_column(con, "runtime_wiki_revisions", "wiki_id", wiki_ids)
                    _delete_by_column(con, "runtime_wiki_entries", "wiki_id", wiki_ids)
                    _delete_by_column(con, "runtime_wikis", "session_id", legacy_sessions)
            if "output_tasks" in tables and "session_id" in _columns(con, "output_tasks"):
                # 清理旧报告任务：关联旧会话或无会话的遗留任务；新会话的渲染/导出任务保留
                if legacy_sessions:
                    _delete_by_column(con, "output_tasks", "session_id", legacy_sessions)
                if "cognitive_sessions" in tables:
                    con.execute(
                        "delete from output_tasks where session_id is null or session_id = '' "
                        "or (session_id not in (select session_id from cognitive_sessions))"
                    )
            if "cognitive_sessions" in tables:
                _delete_by_column(con, "cognitive_sessions", "session_id", legacy_sessions)
            con.commit()
            if vacuum_sqlite:
                con.execute("vacuum")
        after = _counts(con, tables)
        return {
            "dry_run": not execute,
            "before": before,
            "after": after,
            "references": refs,
            "legacy_sessions": len(legacy_sessions),
            "backup_path": backup_path,
            "deleted": {t: before.get(t, 0) - after.get(t, 0) for t in before},
        }
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", default="sqlite:///reqradar_dev.db")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--backup-dir", default=None)
    parser.add_argument("--include-dimensions", action="store_true", default=True)
    parser.add_argument("--vacuum-sqlite", action="store_true")
    args = parser.parse_args()
    result = cleanup(
        args.database_url,
        execute=bool(args.execute and not args.dry_run),
        backup_dir=args.backup_dir,
        vacuum_sqlite=args.vacuum_sqlite,
        include_dimensions=args.include_dimensions,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
