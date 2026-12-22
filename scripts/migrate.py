#!/usr/bin/env python3
"""统一迁移执行入口。

ReqRadar 存在两个迁移域（不合并迁移代码，但统一按顺序编排执行）：
1. 主业务迁移：根 alembic.ini（public schema）
2. knowledge 迁移：services/knowledge/alembic.ini（knowledge schema，P1 建立）

用法：
    python scripts/migrate.py [--skip-knowledge] [--main|--knowledge] [-- revision]

默认按固定顺序执行：main -> knowledge（若 knowledge 迁移配置不存在则跳过并提示）。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN_INI = ROOT / "alembic.ini"
KNOWLEDGE_INI = ROOT / "services" / "knowledge" / "alembic.ini"


def run_alembic(ini: Path, revision: str) -> int:
    cmd = [sys.executable, "-m", "alembic", "-c", str(ini), "upgrade", revision]
    print(f"[migrate] {' '.join(cmd)}", flush=True)
    return subprocess.run(cmd, cwd=ROOT).returncode


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", action="store_true", help="只执行主业务迁移")
    parser.add_argument("--knowledge", action="store_true", help="只执行 knowledge 迁移")
    parser.add_argument("--skip-knowledge", action="store_true", help="跳过 knowledge 迁移")
    parser.add_argument("revision", nargs="?", default="head", help="目标 revision（默认 head）")
    args = parser.parse_args()

    run_main = args.main or not args.knowledge
    run_knowledge = not args.main and not args.skip_knowledge
    if args.knowledge and not args.main:
        run_knowledge = True

    if run_main:
        rc = run_alembic(MAIN_INI, args.revision)
        if rc != 0:
            print("[migrate] 主业务迁移失败", file=sys.stderr)
            return rc

    if run_knowledge:
        if KNOWLEDGE_INI.exists():
            rc = run_alembic(KNOWLEDGE_INI, args.revision)
            if rc != 0:
                print("[migrate] knowledge 迁移失败", file=sys.stderr)
                return rc
        else:
            print(f"[migrate] 未找到 {KNOWLEDGE_INI}，跳过 knowledge 迁移（P1 将建立）")

    print("[migrate] 全部迁移完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
