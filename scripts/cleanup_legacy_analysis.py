"""旧分析数据盘点/备份/清理脚本（幂等，可重复执行，不动新分析域表）。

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

# 旧分析域表（仅这些表允许清理）；新分析域表绝不触碰。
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
PROTECTED_REFERENCE_TABLES = ("knowledge_outbox", "project_cognition_version", "run", "artifact")


def _connect(url: str) -> sqlite3.Connection:
    path = url.replace("sqlite:///", "").replace("sqlite://", "")
    if not path or path.startswith("postgresql"):
        raise SystemExit("此脚本面向 SQLite 开发库副本；PostgreSQL 请使用 pg_dump + 等价 DELETE SQL")
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return con


def _existing_tables(con: sqlite3.Connection) -> set[str]:
    return {r[0] for r in con.execute("select name from sqlite_master where type='table'")}


def _counts(con: sqlite3.Connection, tables: set[str]) -> dict[str, int]:
    return {t: con.execute(f"select count(*) from {t}").fetchone()[0] for t in LEGACY_TABLES if t in tables}


def _reference_audit(con: sqlite3.Connection, tables: set[str]) -> dict:
    audit: dict = {"knowledge_outbox_session_refs": 0, "protected_tables": {}}
    if "knowledge_outbox" in tables:
        cols = {r[1] for r in con.execute("pragma table_info(knowledge_outbox)")}
        if "session_id" in cols:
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


def cleanup(database_url: str, *, execute: bool = False, backup_dir: str | None = None) -> dict:
    con = _connect(database_url)
    try:
        tables = _existing_tables(con)
        before = _counts(con, tables)
        refs = _reference_audit(con, tables)
        backup_path = None
        if execute:
            if refs["knowledge_outbox_session_refs"] and "knowledge_outbox" in tables:
                # knowledge_outbox 逻辑引用同一 DB；清理前保留 outbox 行（不删除），仅置空不破坏投递。
                pass
            if backup_dir:
                backup_path = _backup(con, tables, Path(backup_dir))
            for t in LEGACY_TABLES:
                if t in tables:
                    con.execute(f"delete from {t}")
            con.commit()
        after = _counts(con, tables)
        return {
            "dry_run": not execute,
            "before": before,
            "after": after,
            "references": refs,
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
    args = parser.parse_args()
    result = cleanup(
        args.database_url,
        execute=bool(args.execute and not args.dry_run),
        backup_dir=args.backup_dir,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
