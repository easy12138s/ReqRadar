"""服务边界 import 检查。"""

from __future__ import annotations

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
