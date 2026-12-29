"""上传大小限制测试：nginx 配置与 ingestion 文档有界读取。"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

ROOT = Path(__file__).resolve().parents[3]


def test_nginx_has_upload_body_limit():
    conf = (ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    assert "client_max_body_size 60m;" in conf


@pytest.mark.asyncio
async def test_ingestion_rejects_oversized_document(monkeypatch):
    from services.ingestion.app import ingest_document

    monkeypatch.setenv("DOCUMENT_UPLOAD_MAX_BYTES", "10")
    upload = UploadFile(BytesIO(b"x" * 11), filename="big.md")
    with pytest.raises(HTTPException) as exc:
        await ingest_document(
            session=None,  # type: ignore[arg-type]
            request=None,  # type: ignore[arg-type]
            project_id="11111111-1111-1111-1111-111111111111",
            file=upload,
            embed=True,
        )
    assert exc.value.status_code == 413
