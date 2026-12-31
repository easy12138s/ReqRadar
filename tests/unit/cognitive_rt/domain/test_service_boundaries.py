"""服务边界 import 检查与旧数据清理脚本测试。"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def test_cognitive_rt_domain_does_not_import_knowledge_service_writes():
    """cognitive-rt 领域层不得直接 import knowledge_service / output_svc 写实现。"""
    files = list((ROOT / "reqradar" / "cognitive_rt" / "domain").glob("*.py"))
    text = "\n".join(p.read_text(encoding="utf-8") for p in files)
    for forbidden in (
        "knowledge_svc.wiki",
        "knowledge_svc.application",
        "output_svc",
        "services.knowledge",
    ):
        assert forbidden not in text


def test_kernel_models_keeps_shared_only_boundary():
    """kernel 不包含分析 v1.3 领域新表定义（仅共享/既有平台模型）。"""
    text = (ROOT / "reqradar" / "kernel" / "models.py").read_text(encoding="utf-8")
    for table in ("__tablename__ = \"conversation\"", "__tablename__ = \"run_result\"", "__tablename__ = \"finalization\""):
        assert table not in text


def test_cleanup_script_is_idempotent_and_preserves_new_tables(tmp_path):
    db = tmp_path / "legacy.db"
    con = sqlite3.connect(db)
    con.executescript(
        """
        CREATE TABLE cognitive_sessions (session_id TEXT PRIMARY KEY, status TEXT);
        CREATE TABLE events (event_id TEXT PRIMARY KEY, session_id TEXT);
        CREATE TABLE checkpoints (checkpoint_id TEXT PRIMARY KEY, session_id TEXT);
        CREATE TABLE dimension_results (id TEXT PRIMARY KEY);
        CREATE TABLE knowledge_outbox (id TEXT PRIMARY KEY, session_id TEXT);
        CREATE TABLE run (id TEXT PRIMARY KEY, session_id TEXT);
        CREATE TABLE artifact (id TEXT PRIMARY KEY);
        INSERT INTO cognitive_sessions VALUES ('s1','COMPLETED'),('s2','ACTIVE');
        INSERT INTO events VALUES ('e1','s1');
        INSERT INTO dimension_results VALUES ('d1');
        INSERT INTO knowledge_outbox VALUES ('o1','s1');
        INSERT INTO run VALUES ('r1','s1');
        INSERT INTO artifact VALUES ('a1');
        """
    )
    con.commit()
    con.close()
    backup = tmp_path / "backup"
    cmd = [
        sys.executable,
        str(ROOT / "scripts" / "cleanup_legacy_analysis.py"),
        "--database-url",
        f"sqlite:///{db}",
        "--execute",
        "--backup-dir",
        str(backup),
    ]
    out1 = subprocess.run(cmd, capture_output=True, text=True, check=True)
    r1 = json.loads(out1.stdout)
    assert r1["after"]["cognitive_sessions"] == 0
    assert r1["after"]["dimension_results"] == 0
    assert r1["references"]["knowledge_outbox_session_refs"] == 1
    assert r1["references"]["protected_tables"]["run"] == 1
    assert r1["backup_path"] and Path(r1["backup_path"]).exists()
    out2 = subprocess.run(cmd, capture_output=True, text=True, check=True)
    r2 = json.loads(out2.stdout)
    assert r2["before"]["cognitive_sessions"] == 0
    assert r2["after"] == r2["before"]
    con = sqlite3.connect(db)
    assert con.execute("select count(*) from run").fetchone()[0] == 1
    assert con.execute("select count(*) from artifact").fetchone()[0] == 1
    con.close()
