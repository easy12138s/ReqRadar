#!/usr/bin/env python3
"""PostgreSQL 备份/恢复演练脚本（含 knowledge schema + AGE graph）。

安全约束：仅允许源库名以 `_test` 结尾或显式 `--allow-non-test`，避免误操作生产库；
恢复目标库名必须包含 `drill`，演练完成后默认清理临时库与容器内 dump 文件。

流程：
1. docker exec <container> pg_dump -Fc 导出源库到容器 /tmp；
2. 创建临时恢复库并 pg_restore --no-owner --no-privileges；
3. 对比源库/恢复库：knowledge schema 表行数 + AGE graph（reqradar_knowledge schema）
   行数 + public 关键表行数；
4. 默认删除临时恢复库与 dump 文件。

用法：
  python scripts/backup_restore_drill.py --source-db reqradar_test --restore-db reqradar_test_restore_drill
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Any

DEFAULT_CONTAINER = "reqradar-postgres-test"


def _docker_exec(container: str, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    cmd = ["docker", "exec", container, *args]
    proc = subprocess.run(cmd, text=True, capture_output=True)
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"docker exec failed ({proc.returncode}): {' '.join(cmd)}\n"
            f"stdout={proc.stdout}\nstderr={proc.stderr}"
        )
    return proc


def _table_counts(
    *, host: str, port: int, user: str, password: str, dbname: str
) -> dict[str, int]:
    import psycopg

    dsn = f"postgresql://{user}:{password}@{host}:{port}/{dbname}"
    counts: dict[str, int] = {}
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            for schema, name in (
                ("knowledge", "knowledge_node"),
                ("knowledge", "node_embedding"),
                ("knowledge", "audit_log"),
                ("knowledge", "approval_batch"),
                ("public", "projects"),
                ("public", "runtime_wikis"),
                ("public", "knowledge_outbox"),
            ):
                cur.execute(f'SELECT count(*) FROM "{schema}"."{name}"')
                counts[f"{schema}.{name}"] = int(cur.fetchone()[0])

            # AGE graph schema 行数（按 label 表求和）
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'reqradar_knowledge' ORDER BY table_name"
            )
            graph_tables = [r[0] for r in cur.fetchall()]
            graph_rows = 0
            for table in graph_tables:
                cur.execute(f'SELECT count(*) FROM reqradar_knowledge."{table}"')
                graph_rows += int(cur.fetchone()[0])
            counts["age.reqradar_knowledge_rows"] = graph_rows
            counts["age.reqradar_knowledge_tables"] = len(graph_tables)
    return counts


def run_drill(
    *,
    container: str = DEFAULT_CONTAINER,
    source_db: str,
    restore_db: str,
    host: str = "127.0.0.1",
    port: int = 5433,
    user: str = "reqradar",
    password: str = "reqradar_dev",
    keep: bool = False,
) -> dict[str, Any]:
    if "drill" not in restore_db:
        raise ValueError("restore_db 名称必须包含 drill（防误删生产库）")
    if restore_db == source_db:
        raise ValueError("restore_db 不能与 source_db 相同")

    dump_path = f"/tmp/{restore_db}.dump"
    _docker_exec(container, ["pg_dump", "-U", user, "-d", source_db, "-Fc", "-f", dump_path])
    _docker_exec(container, ["dropdb", "--if-exists", "-U", user, restore_db])
    _docker_exec(container, ["createdb", "-U", user, restore_db])
    try:
        restore = _docker_exec(
            container,
            [
                "pg_restore",
                "--no-owner",
                "--no-privileges",
                "-U",
                user,
                "-d",
                restore_db,
                dump_path,
            ],
            check=False,
        )
        if restore.returncode != 0:
            # pg_restore 对已存在扩展/权限的告警可能非零退出；记录但继续做行数校验
            print(f"pg_restore warnings/errors:\n{restore.stderr}", file=sys.stderr)
        source_counts = _table_counts(
            host=host, port=port, user=user, password=password, dbname=source_db
        )
        restored_counts = _table_counts(
            host=host, port=port, user=user, password=password, dbname=restore_db
        )
        mismatches = {
            key: {"source": value, "restored": restored_counts.get(key)}
            for key, value in source_counts.items()
            if restored_counts.get(key) != value
        }
        report = {
            "ok": not mismatches,
            "container": container,
            "source_db": source_db,
            "restore_db": restore_db,
            "source_counts": source_counts,
            "restored_counts": restored_counts,
            "mismatches": mismatches,
            "pg_restore_returncode": restore.returncode,
        }
    finally:
        if not keep:
            _docker_exec(container, ["dropdb", "--if-exists", "-U", user, restore_db], check=False)
            _docker_exec(container, ["rm", "-f", dump_path], check=False)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="PostgreSQL 备份/恢复演练（knowledge + AGE）")
    parser.add_argument("--container", default=os.environ.get("PG_CONTAINER", DEFAULT_CONTAINER))
    parser.add_argument("--source-db", default="reqradar_test")
    parser.add_argument("--restore-db", default="reqradar_test_restore_drill")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5433)
    parser.add_argument("--user", default="reqradar")
    parser.add_argument("--password", default="reqradar_dev")
    parser.add_argument("--keep", action="store_true", help="保留恢复库供人工检查")
    parser.add_argument("--allow-non-test", action="store_true")
    args = parser.parse_args()
    if not args.source_db.endswith("_test") and not args.allow_non_test:
        print("拒绝操作非 _test 库（除非显式 --allow-non-test）", file=sys.stderr)
        return 2
    report = run_drill(
        container=args.container,
        source_db=args.source_db,
        restore_db=args.restore_db,
        host=args.host,
        port=args.port,
        user=args.user,
        password=args.password,
        keep=args.keep,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
