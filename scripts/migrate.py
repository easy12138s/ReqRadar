#!/usr/bin/env python3
"""统一迁移执行入口。

ReqRadar 存在两个迁移域（不合并迁移代码，但统一按顺序编排执行）：
1. 主业务迁移：根 alembic.ini（public schema）
2. knowledge 迁移：services/knowledge/alembic.ini（knowledge schema，独立版本表）

用法：
    python scripts/migrate.py [--main] [--knowledge] [--skip-knowledge]
                              [--main-revision REV] [--knowledge-revision REV]
                              [revision]

默认按固定顺序执行：main -> knowledge。
- `--main` / `--knowledge` 可单独指定范围；两者同时传入或都不传时执行两个域；
- 目标 revision 分别用 `--main-revision` / `--knowledge-revision` 指定（默认 head）；
- 兼容旧用法：仅执行单个域时可用位置参数 revision 指定该域目标版本；
  两个域同时执行时位置参数仅接受 head（或省略），避免把一个域的 revision 误用到另一个域。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN_INI = ROOT / "alembic.ini"
KNOWLEDGE_INI = ROOT / "services" / "knowledge" / "alembic.ini"


def run_alembic(ini: Path, revision: str, *, env: dict[str, str] | None = None) -> int:
    cmd = [sys.executable, "-m", "alembic", "-c", str(ini), "upgrade", revision]
    print(f"[migrate] {' '.join(cmd)}", flush=True)
    return subprocess.run(cmd, cwd=ROOT, env=env).returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按顺序执行 ReqRadar 主库与 knowledge 迁移")
    parser.add_argument("--main", action="store_true", help="执行主业务迁移")
    parser.add_argument("--knowledge", action="store_true", help="执行 knowledge 迁移")
    parser.add_argument("--skip-knowledge", action="store_true", help="跳过 knowledge 迁移")
    parser.add_argument(
        "--main-revision", default=None, help="主业务迁移目标 revision（默认 head）"
    )
    parser.add_argument(
        "--knowledge-revision", default=None, help="knowledge 迁移目标 revision（默认 head）"
    )
    parser.add_argument(
        "revision",
        nargs="?",
        default=None,
        help="兼容旧用法：单域迁移时的目标 revision（默认 head）",
    )
    args = parser.parse_args(argv)

    if args.skip_knowledge and args.knowledge:
        parser.error("--skip-knowledge 与 --knowledge 不能同时使用")

    run_main = args.main or not args.knowledge
    run_knowledge = args.knowledge or (not args.main and not args.skip_knowledge)
    if args.skip_knowledge:
        run_knowledge = False
    if not run_main and not run_knowledge:
        parser.error("至少需要执行一个迁移域")

    both = run_main and run_knowledge
    if args.revision and args.revision != "head" and both:
        if not args.main_revision and not args.knowledge_revision:
            parser.error(
                "同时迁移两个域时请使用 --main-revision / --knowledge-revision 分别指定目标版本"
            )

    main_target = (
        args.main_revision or (args.revision if run_main and not run_knowledge else None) or "head"
    )
    knowledge_target = (
        args.knowledge_revision
        or (args.revision if run_knowledge and not run_main else None)
        or "head"
    )

    if run_main:
        rc = run_alembic(MAIN_INI, main_target)
        if rc != 0:
            print("[migrate] 主业务迁移失败", file=sys.stderr)
            return rc

    if run_knowledge:
        if KNOWLEDGE_INI.exists():
            rc = run_alembic(KNOWLEDGE_INI, knowledge_target)
            if rc != 0:
                print("[migrate] knowledge 迁移失败", file=sys.stderr)
                return rc
        else:
            print(f"[migrate] 未找到 {KNOWLEDGE_INI}，跳过 knowledge 迁移", file=sys.stderr)
            return 1

    print("[migrate] 全部迁移完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
