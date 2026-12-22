#!/usr/bin/env python3
"""P0-A 兼容性验证脚本：PostgreSQL 17 + AGE + pgvector + zhparser + ReqRadar 迁移。

前置：
- Docker / Docker Compose 可用；
- 已构建 reqradar-postgres:17 镜像（docker compose --profile test build postgres-test）；
- 本脚本只操作 reqradar-postgres-test / reqradar_test，不触碰开发/生产库。

用法：
    python scripts/p0a_verify.py [--skip-migrate] [--keep]

退出码：0 全部通过；1 验证失败；2 基础设施/前置失败。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ["docker", "compose", "--profile", "test"]
CONTAINER = "reqradar-postgres-test"
DB_USER = "reqradar"
DB_NAME = "reqradar_test"
DB_PORT = os.environ.get("POSTGRES_TEST_PORT", "5433")


def run(
    cmd: list[str], *, check: bool = True, env: dict | None = None
) -> subprocess.CompletedProcess:
    print("+", " ".join(cmd), flush=True)
    proc = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, env=env)
    if proc.stdout.strip():
        print(proc.stdout.rstrip())
    if proc.stderr.strip():
        print(proc.stderr.rstrip(), file=sys.stderr)
    if check and proc.returncode != 0:
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd)}")
    return proc


def psql(
    sql: str,
    *,
    user: str = DB_USER,
    password: str = "reqradar_dev",
    check: bool = True,
) -> subprocess.CompletedProcess:
    cmd = [
        "docker",
        "exec",
        "-e",
        f"PGPASSWORD={password}",
        CONTAINER,
        "psql",
        "-v",
        "ON_ERROR_STOP=1",
        "-h",
        "127.0.0.1",
        "-U",
        user,
        "-d",
        DB_NAME,
        "-At",
        "-c",
        sql,
    ]
    return run(cmd, check=check)


def wait_healthy(timeout_s: int = 180) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        proc = run(
            ["docker", "inspect", "-f", "{{.State.Health.Status}}", CONTAINER],
            check=False,
        )
        status = (proc.stdout or "").strip()
        if proc.returncode == 0 and status == "healthy":
            print("postgres-test healthy")
            return
        time.sleep(2)
    raise RuntimeError(f"postgres-test 未在 {timeout_s}s 内 healthy")


def check_sql() -> None:
    checks = {
        "extensions": (
            "SELECT string_agg(extname, ',' ORDER BY extname) FROM pg_extension "
            "WHERE extname IN ('age','vector','zhparser')",
            "age,vector,zhparser",
        ),
        "chinese_fts": (
            "SELECT count(*) FROM pg_ts_config WHERE cfgname='chinese'",
            "1",
        ),
        "age_graph": (
            "SELECT count(*) FROM ag_catalog.ag_graph WHERE name='reqradar_knowledge'",
            "1",
        ),
        "knowledge_schema": (
            "SELECT count(*) FROM information_schema.schemata WHERE schema_name='knowledge'",
            "1",
        ),
        "runtime_role": (
            "SELECT count(*) FROM pg_roles WHERE rolname='knowledge_runtime'",
            "1",
        ),
    }
    failed: list[str] = []
    for name, (sql, expected) in checks.items():
        proc = psql(sql)
        actual = (proc.stdout or "").strip().splitlines()[-1] if proc.stdout else ""
        ok = actual == expected
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {actual!r} (expected {expected!r})")
        if not ok:
            failed.append(name)
    if failed:
        raise RuntimeError(f"SQL checks failed: {failed}")

    # 中文全文检索 + pgvector 基本可用性
    fts = psql(
        "SELECT to_tsvector('chinese', '用户登录鉴权') @@ plainto_tsquery('chinese', '登录')"
    )
    print("[INFO] chinese FTS probe:", (fts.stdout or "").strip())
    vec = psql("SELECT '[1,0,0]'::vector <#> '[1,0,0]'::vector")
    print("[INFO] pgvector probe:", (vec.stdout or "").strip())

    # AGE 事务内写入 + 回滚（不留下探针数据）
    age_sql = """
    BEGIN;
    LOAD 'age';
    SET LOCAL search_path = ag_catalog, public, knowledge;
    SELECT count(*) FROM ag_catalog.cypher('reqradar_knowledge', $$
        CREATE (n:CompatProbe {id: 'p0a-probe'}) RETURN n
    $$) AS (result ag_catalog.agtype);
    ROLLBACK;
    """
    run(
        [
            "docker",
            "exec",
            "-e",
            f"PGPASSWORD={'reqradar_dev'}",
            CONTAINER,
            "psql",
            "-v",
            "ON_ERROR_STOP=1",
            "-h",
            "127.0.0.1",
            "-U",
            DB_USER,
            "-d",
            DB_NAME,
            "-At",
            "-c",
            age_sql,
        ]
    )
    print("[PASS] AGE graph Cypher create + rollback")

    # 运行时角色连接与权限探针
    role_user = os.environ.get("KNOWLEDGE_DB_USER", "knowledge_runtime")
    role_pw = os.environ.get("KNOWLEDGE_DB_PASSWORD", "knowledge_runtime_dev")
    role = psql(
        "SELECT current_user, has_schema_privilege(current_user,'knowledge','USAGE'), "
        "has_schema_privilege(current_user,'knowledge','CREATE')",
        user=role_user,
        password=role_pw,
    )
    print("[INFO] runtime role probe:", (role.stdout or "").strip())

    # 运行时角色对 knowledge schema 的 DML 权限（由默认权限自动授予）
    psql(
        "DROP TABLE IF EXISTS knowledge.p0a_perm_probe; CREATE TABLE knowledge.p0a_perm_probe (id int primary key);"
    )
    psql(
        "INSERT INTO knowledge.p0a_perm_probe VALUES (1); "
        "SELECT count(*) FROM knowledge.p0a_perm_probe; "
        "DELETE FROM knowledge.p0a_perm_probe;",
        user=role_user,
        password=role_pw,
    )
    psql("DROP TABLE knowledge.p0a_perm_probe;")
    print("[PASS] runtime role DML on knowledge schema (no CREATE)")

    # 运行时角色 AGE 访问（依赖 session_preload_libraries='age'，不再显式 LOAD）
    age_role_sql = """
    BEGIN;
    SET LOCAL search_path = ag_catalog, public, knowledge;
    SELECT count(*) FROM ag_catalog.cypher('reqradar_knowledge', $$
        CREATE (n:CompatRoleProbe {id: 'p0a-role-probe'}) RETURN n
    $$) AS (result ag_catalog.agtype);
    ROLLBACK;
    """
    proc = run(
        [
            "docker",
            "exec",
            "-e",
            f"PGPASSWORD={role_pw}",
            CONTAINER,
            "psql",
            "-v",
            "ON_ERROR_STOP=1",
            "-h",
            "127.0.0.1",
            "-U",
            role_user,
            "-d",
            DB_NAME,
            "-At",
            "-c",
            age_role_sql,
        ],
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "runtime role AGE access failed（需要评估 LOAD 'age'/ag_catalog 权限或调整角色配置）"
        )
    print("[PASS] runtime role AGE graph Cypher create + rollback")


def check_migrate() -> None:
    env = os.environ.copy()
    env["DATABASE_URL"] = (
        f"postgresql+asyncpg://{DB_USER}:reqradar_dev@127.0.0.1:{DB_PORT}/{DB_NAME}"
    )
    print("Running ReqRadar alembic upgrade head against", env["DATABASE_URL"])
    run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env)
    heads = psql("SELECT version_num FROM alembic_version")
    print("[PASS] alembic upgrade head ->", (heads.stdout or "").strip())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-migrate", action="store_true")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()

    try:
        run(COMPOSE + ["up", "-d", "postgres-test"])
        wait_healthy()
        check_sql()
        if not args.skip_migrate:
            check_migrate()
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    finally:
        if not args.keep:
            subprocess.run(COMPOSE + ["stop", "postgres-test"], cwd=ROOT, check=False)
    print("P0-A verification PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
