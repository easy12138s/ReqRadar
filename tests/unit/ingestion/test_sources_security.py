"""ProjectSource 地址安全校验测试：SSRF、协议限制、允许主机与本地根目录。"""

from __future__ import annotations

import pytest

from reqradar.ingestion.sources import SourceAccessError, validate_source_location


def _public_dns(monkeypatch):
    def _resolve(host, *args, **kwargs):
        ip = "10.0.0.8" if host == "knowledge-service" else "93.184.216.34"
        return [(None, None, None, None, (ip, 443))]

    monkeypatch.setattr("reqradar.kernel.url_safety.socket.getaddrinfo", _resolve)


def test_git_source_rejects_unsafe_urls(monkeypatch):
    _public_dns(monkeypatch)
    for bad in (
        "file:///etc/passwd",
        "ssh://git@github.com/example/repo.git",
        "git://github.com/example/repo.git",
        "git@github.com:example/repo.git",
        "http://169.254.169.254/latest/meta-data",
        "http://knowledge-service:8006/",
        "https://user:pass@github.com/example/repo.git",
    ):
        with pytest.raises(SourceAccessError):
            validate_source_location("git", bad)


def test_git_source_respects_allowed_hosts(monkeypatch):
    _public_dns(monkeypatch)
    monkeypatch.setenv("GIT_ALLOWED_HOSTS", "github.com")
    assert (
        validate_source_location("git", "https://github.com/example/repo.git")
        == "https://github.com/example/repo.git"
    )
    with pytest.raises(SourceAccessError):
        validate_source_location("git", "https://gitlab.com/example/repo.git")


def test_local_source_requires_allowed_root_and_rejects_urls(tmp_path, monkeypatch):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv("PROJECT_SOURCE_ROOTS", str(allowed))

    assert validate_source_location("local", str(allowed / "repo")) == str(allowed / "repo")
    with pytest.raises(SourceAccessError):
        validate_source_location("local", str(outside / "repo"))
    with pytest.raises(SourceAccessError):
        validate_source_location("local", str(allowed))
    with pytest.raises(SourceAccessError):
        validate_source_location("local", "https://github.com/example/repo.git")


def test_git_source_rejects_unresolvable_host(monkeypatch):
    def _fail(*args, **kwargs):
        raise OSError("dns failure")

    monkeypatch.setattr("reqradar.kernel.url_safety.socket.getaddrinfo", _fail)
    with pytest.raises(SourceAccessError):
        validate_source_location("git", "https://github.com/example/repo.git")


def test_prepare_repo_validates_url_before_clone(tmp_path, monkeypatch):
    from reqradar.ingestion.sources import _prepare_repo

    monkeypatch.setattr(
        "reqradar.ingestion.sources.subprocess.run",
        lambda *args, **kwargs: pytest.fail("不应执行 git clone"),
    )
    with pytest.raises(SourceAccessError):
        _prepare_repo("http://169.254.169.254/latest/meta-data", tmp_path / "cache")
