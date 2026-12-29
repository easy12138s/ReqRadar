"""需求文档转换适配：markitdown 转换、图片资产提取与安全存储。

只依赖标准库处理 Office 内嵌图片；PDF 图片提取与 OCR/VLM 为可选能力，
不可用时保留图片引用/给出告警，不阻塞文本转换。
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from reqradar.ingestion.parsers.document_parser import DocumentParser, markitdown_version
from reqradar.kernel.exceptions import IngestionException

SUPPORTED_REQUIREMENT_EXTENSIONS = frozenset(
    {".md", ".markdown", ".txt", ".pdf", ".docx", ".pptx", ".xlsx", ".html", ".htm"}
)
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"})
_OFFICE_MEDIA_PREFIXES = ("word/media/", "ppt/media/", "xl/media/")
_DATA_URI_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(data:image/[^)]*\)")
_HEADING_RE = re.compile(r"^#{1,6}\s+\S", re.MULTILINE)
_H1_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return max(1, int(raw)) if raw else default
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def requirement_document_max_bytes() -> int:
    return _env_int("REQUIREMENT_DOCUMENT_MAX_BYTES", 20 * 1024 * 1024)


def max_assets_per_document() -> int:
    return _env_int("REQUIREMENT_DOC_MAX_ASSETS", 100)


def max_asset_bytes() -> int:
    return _env_int("REQUIREMENT_DOC_MAX_ASSET_BYTES", 5 * 1024 * 1024)


def requirement_publish_v2_enabled() -> bool:
    """需求发布新流程开关；默认开启，可通过环境变量关闭回退旧流程。"""
    return _env_bool("REQUIREMENT_PUBLISH_V2_ENABLED", True)


def image_ocr_enabled() -> bool:
    return _env_bool("REQUIREMENT_IMAGE_OCR_ENABLED", False)


def default_l0_root() -> Path:
    explicit = os.environ.get("L0_STORAGE_PATH", "").strip()
    if explicit:
        return Path(explicit)
    return Path(os.environ.get("PROJECT_DATA_DIR", "data")) / "l0"


def safe_storage_path(l0_root: Path, relative_path: str) -> Path:
    """把相对存储路径解析到 L0 根内，拒绝绝对路径与路径穿越。"""
    root = Path(l0_root).resolve()
    raw = str(relative_path or "").replace("\\", "/").strip()
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ValueError("非法资产存储路径")
    candidate = Path(raw)
    if any(part in {"", ".", ".."} for part in candidate.parts):
        raise ValueError("非法资产存储路径")
    resolved = (root / candidate).resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError("资产存储路径越界")
    return resolved


def validate_requirement_filename(filename: str) -> str:
    """校验需求文档扩展名并返回小写后缀。"""
    raw = str(filename or "").replace("\\", "/").replace("\x00", "")
    base = raw.rsplit("/", 1)[-1].strip()
    if not base or base in {".", ".."}:
        raise IngestionException("文件名不能为空")
    suffix = Path(base).suffix.lower()
    if suffix not in SUPPORTED_REQUIREMENT_EXTENSIONS and suffix not in IMAGE_EXTENSIONS:
        raise IngestionException(
            f"不支持的需求文档类型: {suffix or '无扩展名'}，支持: "
            + ", ".join(sorted(SUPPORTED_REQUIREMENT_EXTENSIONS | IMAGE_EXTENSIONS))
        )
    return suffix


@dataclass
class ImageInterpretation:
    text: str = ""
    status: str = "skipped"
    source: str = "none"
    warning: str | None = None


class ImageInterpreter:
    """图片 OCR/VLM 适配接口。默认关闭，仅保留图片引用与告警。"""

    def __init__(
        self,
        *,
        enabled: bool | None = None,
        backend: str | None = None,
        client: Any | None = None,
    ) -> None:
        self.enabled = image_ocr_enabled() if enabled is None else enabled
        self.backend = (backend or os.environ.get("REQUIREMENT_IMAGE_OCR_BACKEND", "")).strip()
        self._client = client

    def interpret(self, image_path: Path, *, mime: str, filename: str) -> ImageInterpretation:
        if not self.enabled:
            return ImageInterpretation(
                status="skipped",
                source="none",
                warning="image_ocr_not_configured",
            )
        base_url = os.environ.get("REQUIREMENT_VISION_BASE_URL", "").strip()
        model = os.environ.get("REQUIREMENT_VISION_MODEL", "").strip()
        if not base_url or not model:
            return ImageInterpretation(
                status="failed",
                source="vision",
                warning="vision_config_missing",
            )
        try:
            data = image_path.read_bytes()
            data_url = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
            prompt = (
                "请提取图片中的文字并描述与软件需求相关的界面/流程/字段/规则信息，"
                "用简洁中文 Markdown 输出，不要编造看不清的内容。"
            )
            payload = {
                "model": model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    }
                ],
                "temperature": 0,
            }
            headers: dict[str, str] = {"Content-Type": "application/json"}
            api_key = os.environ.get("REQUIREMENT_VISION_API_KEY", "").strip()
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            import httpx

            client = self._client or httpx
            if self._client is not None:
                response = client.post(
                    f"{base_url.rstrip('/')}/chat/completions", json=payload, headers=headers
                )
            else:
                with httpx.Client(timeout=60) as http_client:
                    response = http_client.post(
                        f"{base_url.rstrip('/')}/chat/completions", json=payload, headers=headers
                    )
            response.raise_for_status()
            body = response.json()
            choices = body.get("choices") or []
            content = ""
            if choices and isinstance(choices[0], dict):
                message = choices[0].get("message") or {}
                raw_content = message.get("content", "")
                if isinstance(raw_content, list):
                    content = "\n".join(
                        str(part.get("text") or "")
                        for part in raw_content
                        if isinstance(part, dict)
                    )
                else:
                    content = str(raw_content or "")
            text = content.strip()
            if not text:
                return ImageInterpretation(
                    status="failed", source="vision", warning="vision_empty_result"
                )
            return ImageInterpretation(text=text, status="done", source="vision")
        except Exception as exc:  # noqa: BLE001 - 图片理解失败降级
            return ImageInterpretation(
                status="failed",
                source="vision",
                warning=f"vision_failed:{type(exc).__name__}",
            )


@dataclass
class ConvertedRequirementDocument:
    markdown: str
    text_content: str
    title: str
    converter: str
    converter_version: str
    source_format: str
    assets: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    section_count: int = 0

    def public_assets(self) -> list[dict[str, Any]]:
        return [public_asset(asset) for asset in self.assets]


def public_asset(asset: dict[str, Any]) -> dict[str, Any]:
    """返回给前端/API 的资产信息，不暴露 L0 文件系统路径。"""
    return {
        key: value
        for key, value in asset.items()
        if key not in {"storage_path", "origin_path"}
    }


def _asset_id_for(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:24]


def _write_asset(
    *,
    data: bytes,
    suffix: str,
    assets_dir: Path,
    l0_root: Path,
    project_id: str,
    raw_context_id: str,
    filename: str,
    source_format: str,
    page_number: int | None = None,
) -> dict[str, Any]:
    digest = hashlib.sha256(data).hexdigest()
    asset_id = digest[:24]
    safe_suffix = suffix.lower() if suffix.lower() in IMAGE_EXTENSIONS else ".bin"
    asset_file = f"{asset_id}{safe_suffix}"
    assets_dir.mkdir(parents=True, exist_ok=True)
    target = assets_dir / asset_file
    if not target.exists():
        target.write_bytes(data)
    rel = target.resolve().relative_to(Path(l0_root).resolve()).as_posix()
    mime = mimetypes.guess_type(f"asset{safe_suffix}")[0] or "application/octet-stream"
    return {
        "asset_id": asset_id,
        "filename": filename[:200] or f"{asset_id}{safe_suffix}",
        "sha256": digest,
        "mime": mime,
        "size_bytes": len(data),
        "source_format": source_format,
        "storage_path": rel,
        "page_number": page_number,
        "extraction_status": "skipped",
        "extracted_text": "",
        "extraction_source": "none",
    }


def _extract_office_assets(
    file_path: Path,
    *,
    suffix: str,
    assets_dir: Path,
    l0_root: Path,
    project_id: str,
    raw_context_id: str,
    warnings: list[str],
) -> list[dict[str, Any]]:
    assets: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        with zipfile.ZipFile(file_path) as zf:
            names = sorted(
                name
                for name in zf.namelist()
                if any(name.startswith(prefix) for prefix in _OFFICE_MEDIA_PREFIXES)
                and Path(name).suffix.lower() in IMAGE_EXTENSIONS
            )
            for name in names:
                if len(assets) >= max_assets_per_document():
                    warnings.append("max_assets_limit_reached")
                    break
                try:
                    info = zf.getinfo(name)
                    if info.file_size > max_asset_bytes():
                        warnings.append(f"asset_too_large:{name}")
                        continue
                    data = zf.read(name)
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"asset_read_failed:{name}:{type(exc).__name__}")
                    continue
                asset = _write_asset(
                    data=data,
                    suffix=Path(name).suffix,
                    assets_dir=assets_dir,
                    l0_root=l0_root,
                    project_id=project_id,
                    raw_context_id=raw_context_id,
                    filename=Path(name).name,
                    source_format=suffix.lstrip("."),
                )
                if asset["asset_id"] in seen:
                    continue
                seen.add(asset["asset_id"])
                assets.append(asset)
    except zipfile.BadZipFile as exc:
        raise IngestionException("文档包损坏，无法提取图片资产") from exc
    return assets


def _extract_pdf_assets(
    file_path: Path,
    *,
    assets_dir: Path,
    l0_root: Path,
    project_id: str,
    raw_context_id: str,
    warnings: list[str],
) -> list[dict[str, Any]]:
    try:
        import fitz  # type: ignore[import-not-found]
    except ImportError:
        warnings.append("pdf_asset_extraction_unavailable")
        return []
    assets: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        doc = fitz.open(str(file_path))
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"pdf_open_failed:{type(exc).__name__}")
        return []
    try:
        for page_index, page in enumerate(doc):
            if len(assets) >= max_assets_per_document():
                warnings.append("max_assets_limit_reached")
                break
            try:
                images = page.get_images(full=True)
            except Exception:  # noqa: BLE001
                continue
            for image_index, image in enumerate(images):
                if len(assets) >= max_assets_per_document():
                    warnings.append("max_assets_limit_reached")
                    break
                xref = image[0]
                try:
                    extracted = doc.extract_image(xref)
                except Exception as exc:  # noqa: BLE001
                    warnings.append(
                        f"pdf_asset_extract_failed:{page_index + 1}:{type(exc).__name__}"
                    )
                    continue
                data = extracted.get("image")
                ext = str(extracted.get("ext") or "png").lower()
                if not data or len(data) > max_asset_bytes():
                    continue
                asset = _write_asset(
                    data=data,
                    suffix=f".{ext}",
                    assets_dir=assets_dir,
                    l0_root=l0_root,
                    project_id=project_id,
                    raw_context_id=raw_context_id,
                    filename=f"page-{page_index + 1}-image-{image_index + 1}.{ext}",
                    source_format="pdf",
                    page_number=page_index + 1,
                )
                if asset["asset_id"] in seen:
                    continue
                seen.add(asset["asset_id"])
                assets.append(asset)
    finally:
        doc.close()
    return assets


def _extract_assets(
    file_path: Path,
    *,
    suffix: str,
    assets_dir: Path,
    l0_root: Path,
    project_id: str,
    raw_context_id: str,
    warnings: list[str],
) -> list[dict[str, Any]]:
    if suffix in {".docx", ".pptx", ".xlsx"}:
        return _extract_office_assets(
            file_path,
            suffix=suffix,
            assets_dir=assets_dir,
            l0_root=l0_root,
            project_id=project_id,
            raw_context_id=raw_context_id,
            warnings=warnings,
        )
    if suffix == ".pdf":
        return _extract_pdf_assets(
            file_path,
            assets_dir=assets_dir,
            l0_root=l0_root,
            project_id=project_id,
            raw_context_id=raw_context_id,
            warnings=warnings,
        )
    if suffix in IMAGE_EXTENSIONS:
        data = file_path.read_bytes()
        if len(data) > max_asset_bytes():
            warnings.append("asset_too_large:document_image")
            return []
        return [
            _write_asset(
                data=data,
                suffix=suffix,
                assets_dir=assets_dir,
                l0_root=l0_root,
                project_id=project_id,
                raw_context_id=raw_context_id,
                filename=file_path.name,
                source_format=suffix.lstrip("."),
            )
        ]
    return []


def _extract_title(markdown: str, fallback: str) -> str:
    match = _H1_RE.search(markdown)
    if match:
        title = match.group(1).strip()
        if title:
            return title[:255]
    return Path(fallback).stem[:255] or "未命名需求"


def _asset_markdown_block(index: int, asset: dict[str, Any]) -> str:
    label = (asset.get("filename") or f"图片{index}")[:100]
    block = f"![图 {index}：{label}](asset://{asset['asset_id']})"
    text = str(asset.get("extracted_text") or "").strip()
    if text:
        source = str(asset.get("extraction_source") or "")
        label_prefix = "[图片文字]" if source == "ocr" else "[图片理解]"
        block += f"\n{label_prefix}\n{text}"
    return block


def convert_requirement_document(
    file_path: Path,
    *,
    l0_root: Path,
    project_id: str,
    raw_context_id: str,
    filename: str,
    interpreter: ImageInterpreter | None = None,
) -> ConvertedRequirementDocument:
    """转换单个需求文档并提取图片资产。"""
    suffix = validate_requirement_filename(filename)
    max_bytes = requirement_document_max_bytes()
    if file_path.stat().st_size > max_bytes:
        raise IngestionException(
            f"需求文档过大（上限 {max_bytes // (1024 * 1024)}MB）"
        )
    warnings: list[str] = []
    raw_text = ""
    if suffix in {".md", ".markdown", ".txt"}:
        raw_text = DocumentParser().parse_file(file_path)
        converter = "plain-text"
    elif suffix in IMAGE_EXTENSIONS:
        raw_text = ""
        converter = "image-asset"
    else:
        raw_text = DocumentParser().parse_file(file_path)
        converter = "markitdown"
    text_content = raw_text.strip()
    if not text_content and suffix not in IMAGE_EXTENSIONS:
        raise IngestionException(
            "文档转换结果为空：可能是扫描版 PDF 或纯图片文档，请启用 OCR 或直接粘贴需求正文"
        )

    assets_dir = file_path.parent / "assets"
    assets = _extract_assets(
        file_path,
        suffix=suffix,
        assets_dir=assets_dir,
        l0_root=l0_root,
        project_id=project_id,
        raw_context_id=raw_context_id,
        warnings=warnings,
    )
    if assets:
        active_interpreter = interpreter or ImageInterpreter()
        for asset in assets:
            storage = safe_storage_path(l0_root, str(asset["storage_path"]))
            result = active_interpreter.interpret(
                storage, mime=str(asset.get("mime") or ""), filename=str(asset.get("filename") or "")
            )
            asset["extraction_status"] = result.status
            asset["extracted_text"] = result.text
            asset["extraction_source"] = result.source
            if result.warning and result.warning not in warnings:
                warnings.append(result.warning)

    markdown = raw_text.strip()
    has_any_text = bool(re.sub(r"!\[[^\]]*\]\([^)]*\)", "", markdown).strip()) or any(
        str(asset.get("extracted_text") or "").strip() for asset in assets
    )
    if not has_any_text:
        # 纯图片/扫描件：有 OCR/图片理解文本则可用，否则保留告警并拒绝静默空需求。
        if assets:
            warnings.append("document_text_empty_image_only")
            # 生成占位内容以便预览；调用方根据 text_empty 决定是否阻止
            raise IngestionException(
                "文档主要包含图片且未提取到文字，请启用 OCR 或手动填写需求描述"
            )
        raise IngestionException("文档转换结果为空")

    if assets:
        blocks = [_asset_markdown_block(idx + 1, asset) for idx, asset in enumerate(assets)]
        matches = list(_DATA_URI_IMAGE_RE.finditer(markdown))
        if matches:
            replaced_count = 0

            def _replace(_: re.Match[str]) -> str:
                nonlocal replaced_count
                if replaced_count >= len(blocks):
                    return ""
                block = blocks[replaced_count]
                replaced_count += 1
                return block

            markdown = _DATA_URI_IMAGE_RE.sub(_replace, markdown)
            remaining = blocks[replaced_count:]
        else:
            remaining = blocks
        if remaining:
            markdown = (markdown.rstrip() + "\n\n## 图片引用\n\n" + "\n\n".join(remaining)).strip()
        # 移除可能残留的 base64 data uri
        markdown = re.sub(r"\(data:image/[^)]*\)", "(asset://unavailable)", markdown)
    elif _DATA_URI_IMAGE_RE.search(markdown):
        markdown = _DATA_URI_IMAGE_RE.sub("", markdown)
        warnings.append("embedded_image_removed_no_asset")

    title = _extract_title(markdown, filename)
    section_count = len(_HEADING_RE.findall(markdown))
    return ConvertedRequirementDocument(
        markdown=markdown,
        text_content=text_content,
        title=title,
        converter=converter,
        converter_version=markitdown_version() if converter == "markitdown" else "1",
        source_format=suffix.lstrip("."),
        assets=assets,
        warnings=warnings,
        section_count=section_count,
    )


def asset_public_from_raw_metadata(raw_metadata: dict[str, Any]) -> list[dict[str, Any]]:
    assets = raw_metadata.get("assets") if isinstance(raw_metadata, dict) else None
    if not isinstance(assets, list):
        return []
    return [public_asset(item) for item in assets if isinstance(item, dict)]


def dump_metadata_json(metadata: dict[str, Any]) -> str:
    return json.dumps(metadata, ensure_ascii=False, default=str)


def new_asset_id() -> str:
    return uuid.uuid4().hex[:24]


def build_asset_payload_from_path(
    path: Path,
    *,
    l0_root: Path,
    storage_path: str,
    asset_id: str | None = None,
) -> dict[str, Any]:
    """测试/工具辅助：按文件生成资产元数据。"""
    del path
    resolved = safe_storage_path(l0_root, storage_path)
    data = resolved.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    return {
        "asset_id": asset_id or digest[:24],
        "filename": resolved.name,
        "sha256": digest,
        "mime": mimetypes.guess_type(resolved.name)[0] or "application/octet-stream",
        "size_bytes": len(data),
        "storage_path": storage_path,
    }
