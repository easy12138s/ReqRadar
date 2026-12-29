"""BFF 输入安全约束测试：文件名净化、归档安全解压、本地目录白名单、URL SSRF 防护。"""

from __future__ import annotations

import io
import stat
import tarfile
import zipfile

import pytest
from fastapi import HTTPException

from services.api.app import (
    _create_from_local,
    _extract_archive,
    _sanitize_upload_filename,
    _validate_git_url,
    _validate_remote_url,
)


def test_sanitize_upload_filename():
    assert _sanitize_upload_filename("../../etc/passwd") == "passwd"
    assert _sanitize_upload_filename("..\\..\\windows\\system32\\x.txt") == "x.txt"
    assert _sanitize_upload_filename("") == "document"
    assert _sanitize_upload_filename("..") == "document"
    assert "\x00" not in _sanitize_upload_filename("a\x00b.md")


def test_zip_extract_rejects_path_traversal(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", "bad")
    with pytest.raises(HTTPException) as exc:
        _extract_archive(buf.getvalue(), "evil.zip", tmp_path / "out")
    assert exc.value.status_code == 400
    assert not (tmp_path / "evil.txt").exists()


def test_tar_extract_rejects_traversal_and_symlink(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        info = tarfile.TarInfo("../evil.txt")
        data = b"bad"
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    with pytest.raises(HTTPException):
        _extract_archive(buf.getvalue(), "evil.tar", tmp_path / "out1")

    buf2 = io.BytesIO()
    with tarfile.open(fileobj=buf2, mode="w") as tf:
        link = tarfile.TarInfo("link")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        tf.addfile(link)
    with pytest.raises(HTTPException):
        _extract_archive(buf2.getvalue(), "link.tar", tmp_path / "out2")

    # 合法归档正常解压
    ok = io.BytesIO()
    with zipfile.ZipFile(ok, "w") as zf:
        info = zipfile.ZipInfo("src/hello.txt")
        info.external_attr = (stat.S_IFREG | 0o644) << 16
        zf.writestr(info, "hello")
    out = tmp_path / "ok"
    _extract_archive(ok.getvalue(), "ok.zip", out)
    assert (out / "src" / "hello.txt").read_text(encoding="utf-8") == "hello"


def test_local_source_restricted_to_allowed_roots(tmp_path, monkeypatch):
    allowed_root = tmp_path / "imports"
    allowed_root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    monkeypatch.setenv("LOCAL_SOURCE_ROOTS", str(allowed_root))

    with pytest.raises(HTTPException) as exc:
        _create_from_local(tmp_path / "dest1", {"local_path": str(outside)})
    assert exc.value.status_code == 400

    inside = allowed_root / "repo"
    inside.mkdir()
    (inside / "a.txt").write_text("ok", encoding="utf-8")
    dest = _create_from_local(tmp_path / "dest2", {"local_path": str(inside)})
    assert (tmp_path / "dest2" / "source" / "a.txt").read_text(encoding="utf-8") == "ok"
    assert dest


def test_git_url_and_remote_url_validation():
    for bad in ("file:///etc/passwd", "-uhelper=evil", "git@github.com:a/b.git", "ssh://host/a"):
        with pytest.raises(HTTPException):
            _validate_git_url(bad)
    assert _validate_git_url("https://github.com/example/repo.git")


@pytest.mark.asyncio
async def test_remote_url_blocks_private_targets():
    for bad in (
        "http://localhost:8080/v1",
        "http://127.0.0.1/v1",
        "http://10.0.0.1/v1",
        "http://169.254.169.254/latest/meta-data",
        "file:///etc/passwd",
        "https://user:pass@api.openai.com/v1",
    ):
        with pytest.raises(HTTPException):
            await _validate_remote_url(bad, label="test")


@pytest.mark.asyncio
async def test_ensure_default_project_source_creates_main_source(
    runtime_pg, tmp_path, monkeypatch
):
    from reqradar.kernel.models import Project, ProjectSource
    from services.api.app import _ensure_default_project_source

    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setenv("PROJECT_SOURCE_ROOTS", str(tmp_path))
    factory = runtime_pg["async_factory"]
    async with factory() as session:
        project = Project(
            name="legacy-project",
            source_type="local",
            repo_path=str(repo),
            status="ready",
        )
        session.add(project)
        await session.flush()
        sources = await _ensure_default_project_source(session, project)
        await session.commit()
        assert len(sources) == 1
        assert sources[0].source_key == "main"
        assert sources[0].source_type == "local"
        assert sources[0].location == str(repo)
        assert sources[0].is_active is True
        again = await _ensure_default_project_source(session, project)
        assert len(again) == 1
        assert again[0].id == sources[0].id
        rows = (
            (
                await session.execute(
                    ProjectSource.__table__.select().where(
                        ProjectSource.project_id == project.id
                    )
                )
            )
            .all()
        )
        assert len(rows) == 1


@pytest.mark.asyncio
async def test_project_source_local_path_cannot_escape_project(tmp_path, monkeypatch):
    from services.api.app import _validate_project_source_location

    data_root = tmp_path / "data"
    own = data_root / "projects" / "p1" / "source"
    other = data_root / "projects" / "other" / "source"
    own.mkdir(parents=True)
    other.mkdir(parents=True)
    monkeypatch.setenv("PROJECT_DATA_DIR", str(data_root))
    monkeypatch.setenv("PROJECT_SOURCE_ROOTS", str(data_root))

    assert await _validate_project_source_location("local", str(own), "p1") == str(own)
    with pytest.raises(HTTPException) as exc:
        await _validate_project_source_location("local", str(other), "p1")
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_project_source_location_validation_blocks_ssrf():
    from services.api.app import _validate_project_source_location

    for bad_type, bad_location in (
        ("git", "http://169.254.169.254/latest/meta-data"),
        ("git", "ssh://git@github.com/example/repo.git"),
        ("git", "git://github.com/example/repo.git"),
        ("git", "file:///etc/passwd"),
        ("local", "https://github.com/example/repo.git"),
    ):
        with pytest.raises(HTTPException) as exc:
            await _validate_project_source_location(bad_type, bad_location)
        assert exc.value.status_code == 400
