"""文档解析器 — markitdown 封装，支持 PDF/DOCX/PPTX/XLSX/HTML/Markdown。

将各种格式文档转化为统一 Markdown 文本。Markdown/纯文本直接读取以兼容
最小化部署与单元测试；其余格式通过 markitdown 惰性转换。
"""

from __future__ import annotations

from pathlib import Path

from reqradar.kernel.exceptions import IngestionException

# markitdown 按需导入（降低启动开销）
_markitdown_available: bool | None = None

_TEXT_SUFFIXES = frozenset({".md", ".markdown", ".txt"})


def _ensure_markitdown() -> None:
    """惰性加载 markitdown，未安装时抛出友好错误。"""
    global _markitdown_available
    if _markitdown_available is not None:
        return

    try:
        from markitdown import MarkItDown  # noqa: F401

        _markitdown_available = True
    except ImportError as e:
        _markitdown_available = False
        raise IngestionException(
            "markitdown 未安装，文档解析不可用。"
            "请运行: pip install 'markitdown[pdf,docx,pptx,xlsx,html]'"
        ) from e


def markitdown_version() -> str:
    """返回已安装 markitdown 版本（未安装时返回 unknown）。"""
    try:
        from importlib.metadata import version

        return version("markitdown")
    except Exception:  # noqa: BLE001 - 元数据缺失不影响解析
        return "unknown"


class DocumentParser:
    """markitdown 封装 — 文件路径/字节流 → Markdown 文本。"""

    MAX_FILE_SIZE_BYTES: int = 50 * 1024 * 1024  # 50MB

    def __init__(self, *, require_markitdown: bool | None = None) -> None:
        # 保留构造签名兼容：纯文本格式无需 markitdown，其他格式按需加载。
        self._force_markitdown = bool(require_markitdown) if require_markitdown is not None else False

    def parse_file(self, file_path: Path) -> str:
        """解析文件为 Markdown 文本。

        Args:
            file_path: 文件路径

        Returns:
            Markdown 文本

        Raises:
            IngestionException: 文件不存在、过大或解析失败
        """
        if not file_path.exists():
            raise IngestionException(
                f"文件不存在: {file_path}",
                detail={"file_path": str(file_path)},
            )

        file_size = file_path.stat().st_size
        if file_size > self.MAX_FILE_SIZE_BYTES:
            raise IngestionException(
                f"文件过大: {file_size} bytes (最大 {self.MAX_FILE_SIZE_BYTES} bytes)",
                detail={"file_path": str(file_path), "file_size": file_size},
            )

        suffix = file_path.suffix.lower()
        if suffix in _TEXT_SUFFIXES and not self._force_markitdown:
            try:
                return file_path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                return file_path.read_text(encoding="utf-8", errors="replace")
            except Exception as e:  # noqa: BLE001
                raise IngestionException(
                    f"文档解析失败: {file_path}",
                    detail={"file_path": str(file_path), "error": str(e)},
                ) from e

        try:
            _ensure_markitdown()
            from markitdown import MarkItDown

            md = MarkItDown()
            result = md.convert(file_path)
            return result.text_content
        except IngestionException:
            raise
        except Exception as e:
            raise IngestionException(
                f"文档解析失败: {file_path}",
                detail={"file_path": str(file_path), "error": str(e)},
            ) from e

    def parse_bytes(self, content: bytes, filename: str, suffix: str = ".tmp") -> str:
        """从字节流解析文档。

        Args:
            content: 文档字节内容
            filename: 文件名（用于推断格式）
            suffix: 临时文件后缀

        Returns:
            Markdown 文本
        """
        import tempfile

        if len(content) > self.MAX_FILE_SIZE_BYTES:
            raise IngestionException(
                f"文件过大: {len(content)} bytes (最大 {self.MAX_FILE_SIZE_BYTES} bytes)",
                detail={"filename": filename, "file_size": len(content)},
            )

        effective_suffix = suffix
        if effective_suffix in {"", ".tmp"} and "." in filename:
            effective_suffix = "." + filename.rsplit(".", 1)[-1].lower()

        if effective_suffix.lower() in _TEXT_SUFFIXES and not self._force_markitdown:
            return content.decode("utf-8", errors="replace")

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=effective_suffix, delete=False) as tmp:
                tmp.write(content)
                tmp_path = Path(tmp.name)

            return self.parse_file(tmp_path)
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
