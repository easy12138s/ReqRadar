#!/usr/bin/env python3
"""knowledge-service 集成测试运行器。

流程：
1. 启动/确认 postgres-test（docker compose --profile test up -d postgres-test）并等待 healthy；
2. 对测试库执行主迁移 + knowledge 迁移（reqradar 管理员连接）；
3. 注入 TEST_KNOWLEDGE_DATABASE_URL（knowledge_runtime 运行时角色）运行
   `pytest tests/integration/knowledge_svc`。

安全约束：测试库名必须以 `_test` 结尾；只操作 postgres-test 容器。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTAINER = "reqradar-postgres-test"
ADMIN_URL = "postgresql+psycopg_async://reqradar:reqradar_dev@127.0.0.1:5433/reqradar_test"
RUNTIME_URL = (
    "postgresql+psycopg_async://knowledge_runtime:knowledge_runtime_dev"
    "@127.0.0.1:5433/reqradar_test"
)


def _run(
    cmd: list[str], *, env: dict | None = None, check: bool = True
) -> subprocess.CompletedProcess:
    print("+", " ".join(cmd), flush=True)
    proc = subprocess.run(cmd, cwd=ROOT, env=env)
    if check and proc.returncode != 0:
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd)}")
    return proc


def _wait_healthy(timeout_s: int = 180) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        proc = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Health.Status}}", CONTAINER],
            cwd=ROOT,
            text=True,
            capture_output=True,
        )
        if proc.returncode == 0 and (proc.stdout or "").strip() == "healthy":
            print("postgres-test healthy")
            return
        time.sleep(2)
    raise RuntimeError(f"{CONTAINER} 未在 {timeout_s}s 内 healthy")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--no-start", action="store_true", help="不启动 postgres-test（假定已运行）"
    )
    parser.add_argument("--skip-migrate", action="store_true", help="跳过迁移（假定已迁移）")
    parser.add_argument("pytest_args", nargs="*", help="透传给 pytest 的额外参数")
    args = parser.parse_args()

    if "reqradar_test" not in RUNTIME_URL or not RUNTIME_URL.endswith("reqradar_test"):
        print("测试库名必须以 _test 结尾", file=sys.stderr)
        return 2

    if not args.no_start:
        _run(["docker", "compose", "--profile", "test", "up", "-d", "postgres-test"])
    _wait_healthy()

    if not args.skip_migrate:
        env = os.environ.copy()
        env["DATABASE_URL"] = ADMIN_URL
        _run([sys.executable, "scripts/migrate.py"], env=env)

    env = os.environ.copy()
    env["TEST_KNOWLEDGE_DATABASE_URL"] = RUNTIME_URL
    env["KNOWLEDGE_DATABASE_URL"] = RUNTIME_URL
    cmd = [sys.executable, "-m", "pytest", "tests/integration/knowledge_svc", *args.pytest_args]
    return _run(cmd, env=env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
