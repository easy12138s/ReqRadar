"""需求文档转换、图片资产与安全路径单元测试。"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from reqradar.ingestion.parsers.document_parser import DocumentParser
from reqradar.ingestion.requirement_docs import (
    ImageInterpreter,
    convert_requirement_document,
    safe_storage_path,
)
from reqradar.kernel.exceptions import IngestionException


def _make_docx_with_image(path: Path) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "word/document.xml",
            "<w:document><w:body><w:p><w:r><w:t>需求正文</w:t></w:r></w:p></w:body></w:document>",
        )
        zf.writestr("word/media/image1.png", b"\x89PNG\r\n\x1a\nfake-png-bytes")


class _FakeInterpreter:
    def __init__(self, text: str = "页面字段：患者姓名、医保类型", *, fail: bool = False) -> None:
        self.text = text
        self.fail = fail
        self.calls = 0

    def interpret(self, image_path: Path, *, mime: str, filename: str):
        from reqradar.ingestion.requirement_docs import ImageInterpretation

        self.calls += 1
        assert image_path.is_file()
        if self.fail:
            return ImageInterpretation(status="failed", source="vision", warning="vision_failed:mock")
        return ImageInterpretation(text=self.text, status="done", source="ocr")


def test_feature_flags_and_limits_from_env(monkeypatch) -> None:
    from reqradar.ingestion.requirement_docs import (
        image_ocr_enabled,
        max_assets_per_document,
        requirement_document_max_bytes,
        requirement_publish_v2_enabled,
    )

    monkeypatch.delenv("REQUIREMENT_PUBLISH_V2_ENABLED", raising=False)
    monkeypatch.delenv("REQUIREMENT_IMAGE_OCR_ENABLED", raising=False)
    assert requirement_publish_v2_enabled() is True
    assert image_ocr_enabled() is False
    monkeypatch.setenv("REQUIREMENT_PUBLISH_V2_ENABLED", "false")
    monkeypatch.setenv("REQUIREMENT_IMAGE_OCR_ENABLED", "true")
    monkeypatch.setenv("REQUIREMENT_DOCUMENT_MAX_BYTES", "12345")
    monkeypatch.setenv("REQUIREMENT_DOC_MAX_ASSETS", "7")
    assert requirement_publish_v2_enabled() is False
    assert image_ocr_enabled() is True
    assert requirement_document_max_bytes() == 12345
    assert max_assets_per_document() == 7


def test_safe_storage_path_rejects_traversal(tmp_path: Path) -> None:
    root = tmp_path / "l0"
    ok = safe_storage_path(root, "proj/raw/assets/a.png")
    assert ok.is_relative_to(root.resolve())
    for bad in ("../evil", "/etc/passwd", "a/../../b", "", "C:/Windows/x"):
        with pytest.raises(ValueError):
            safe_storage_path(root, bad)


def test_convert_markdown_document_and_title(tmp_path: Path) -> None:
    raw_dir = tmp_path / "proj" / "raw"
    raw_dir.mkdir(parents=True)
    file_path = raw_dir / "req.md"
    file_path.write_text("# 医保限价需求\n\n## 规则\n\n按目录配置限价。", encoding="utf-8")
    result = convert_requirement_document(
        file_path,
        l0_root=tmp_path,
        project_id="proj",
        raw_context_id="raw",
        filename="req.md",
    )
    assert result.title == "医保限价需求"
    assert result.converter == "plain-text"
    assert result.assets == []
    assert "按目录配置限价" in result.markdown
    assert result.section_count == 2


def test_convert_docx_extracts_image_asset_and_placeholder(tmp_path: Path, monkeypatch) -> None:
    raw_dir = tmp_path / "proj" / "raw"
    raw_dir.mkdir(parents=True)
    file_path = raw_dir / "req.docx"
    _make_docx_with_image(file_path)
    monkeypatch.setattr(
        DocumentParser,
        "parse_file",
        lambda self, fp: "# 需求\n\n![image](data:image/png;base64,...)\n\n页面描述",
    )
    result = convert_requirement_document(
        file_path,
        l0_root=tmp_path,
        project_id="proj",
        raw_context_id="raw",
        filename="req.docx",
        interpreter=_FakeInterpreter(),
    )
    assert len(result.assets) == 1
    asset = result.assets[0]
    assert asset["asset_id"]
    assert asset["mime"] == "image/png"
    assert asset["extraction_status"] == "done"
    assert asset["extracted_text"].startswith("页面字段")
    assert f"asset://{asset['asset_id']}" in result.markdown
    assert "[图片文字]" in result.markdown
    assert "data:image" not in result.markdown
    assert safe_storage_path(tmp_path, asset["storage_path"]).is_file()
    public = result.public_assets()[0]
    assert "storage_path" not in public


def test_convert_image_only_requires_ocr_text(tmp_path: Path) -> None:
    raw_dir = tmp_path / "proj" / "raw"
    raw_dir.mkdir(parents=True)
    file_path = raw_dir / "screen.png"
    file_path.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    with pytest.raises(IngestionException, match="未提取到文字"):
        convert_requirement_document(
            file_path,
            l0_root=tmp_path,
            project_id="proj",
            raw_context_id="raw",
            filename="screen.png",
            interpreter=ImageInterpreter(enabled=False),
        )
    result = convert_requirement_document(
        file_path,
        l0_root=tmp_path,
        project_id="proj",
        raw_context_id="raw",
        filename="screen.png",
        interpreter=_FakeInterpreter("图片中的需求文字"),
    )
    assert "asset://" in result.markdown
    assert "[图片文字]" in result.markdown
    assert "图片中的需求文字" in result.markdown


def test_convert_rejects_unsupported_extension(tmp_path: Path) -> None:
    file_path = tmp_path / "req.exe"
    file_path.write_bytes(b"MZ")
    with pytest.raises(IngestionException, match="不支持的需求文档类型"):
        convert_requirement_document(
            file_path,
            l0_root=tmp_path,
            project_id="proj",
            raw_context_id="raw",
            filename="req.exe",
        )


def test_ocr_failure_keeps_image_and_warns(tmp_path: Path, monkeypatch) -> None:
    raw_dir = tmp_path / "proj" / "raw"
    raw_dir.mkdir(parents=True)
    file_path = raw_dir / "req.docx"
    _make_docx_with_image(file_path)
    monkeypatch.setattr(
        DocumentParser,
        "parse_file",
        lambda self, fp: "# 需求\n\n正文内容足够长",
    )
    result = convert_requirement_document(
        file_path,
        l0_root=tmp_path,
        project_id="proj",
        raw_context_id="raw",
        filename="req.docx",
        interpreter=_FakeInterpreter(fail=True),
    )
    assert result.assets[0]["extraction_status"] == "failed"
    assert "vision_failed:mock" in result.warnings
    assert "## 图片引用" in result.markdown
