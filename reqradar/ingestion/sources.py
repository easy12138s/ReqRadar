"""项目源码数据源的通用物化工具。

- Git 为版本真相源：按固定 commit 通过 ``git archive`` 提取到临时工作目录，不保存快照元数据表；
- 本地目录仅允许在运行时配置 ``PROJECT_SOURCE_ROOTS`` 白名单内访问；
- 开源代码不包含任何本机路径或仓库名。
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

from reqradar.kernel.url_safety import UnsafeUrlError, validate_public_url

_SHA_RE = re.compile(r"^[0-9a-fA-F]{1,64}$")
_DEFAULT_IGNORE = shutil.ignore_patterns(
    ".git", "__pycache__", ".venv", "venv", "node_modules", ".mypy_cache", ".pytest_cache"
)


class SourceAccessError(ValueError):
    """数据源路径不在允许范围内或不是合法 Git 仓库。"""


def allowed_source_roots() -> list[Path]:
    raw = os.environ.get("PROJECT_SOURCE_ROOTS", "")
    parts = [p.strip() for p in raw.split(os.pathsep) if p.strip()]
    roots = [Path(p).expanduser().resolve() for p in parts]
    # 项目卷内的默认上传/本地数据源必须始终可物化，即使部署额外配置了 /repos 等根目录
    data_root = Path(os.environ.get("PROJECT_DATA_DIR", "/app/data")).expanduser().resolve()
    if data_root not in roots:
        roots.append(data_root)
    return roots


def _is_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https", "ssh", "git"}


def _ensure_allowed(location: Path) -> Path:
    resolved = location.expanduser().resolve()
    roots = allowed_source_roots()
    if roots and not any(
        resolved != root and resolved.is_relative_to(root) for root in roots
    ):
        raise SourceAccessError(f"本地数据源路径不在 PROJECT_SOURCE_ROOTS 允许范围内: {resolved}")
    if not roots:
        raise SourceAccessError(
            "未配置 PROJECT_SOURCE_ROOTS，拒绝访问本地数据源目录；请配置运行时允许根目录或使用 Git URL"
        )
    return resolved


def _run_git(args: list[str], *, cwd: Path | None = None) -> str:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ALLOW_PROTOCOL"] = "http:https"
    timeout = max(5.0, float(os.environ.get("GIT_CLONE_TIMEOUT_SECONDS", "120")))
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise SourceAccessError(f"Git 操作超时（>{timeout:.0f}s）") from exc
    return result.stdout.strip()


def _validate_git_allowed_host(url: str, *, label: str = "Git 仓库地址") -> str:
    raw = validate_public_url(url, label=label)
    parsed = urlparse(raw)
    allowed_env = os.environ.get("GIT_ALLOWED_HOSTS", "").strip()
    if allowed_env:
        allowed_hosts = {h.strip().lower() for h in allowed_env.split(",") if h.strip()}
        if (parsed.hostname or "").lower() not in allowed_hosts:
            raise SourceAccessError(f"{label} 主机不在允许列表中")
    return raw


def validate_source_location(source_type: str, location: str | None) -> str:
    """统一校验 ProjectSource 地址：git 仅允许公网 http/https，本地路径受允许根目录约束。"""
    if source_type not in {"git", "local", "upload"}:
        raise SourceAccessError(f"不支持的数据源类型: {source_type}")
    raw = str(location or "").strip()
    if not raw:
        raise SourceAccessError("数据源 location 不能为空")
    if source_type == "git":
        parsed = urlparse(raw)
        if parsed.scheme in {"http", "https"}:
            try:
                return _validate_git_allowed_host(raw)
            except UnsafeUrlError as exc:
                raise SourceAccessError(str(exc)) from exc
        if "://" in raw or raw.startswith("git@"):
            raise SourceAccessError("Git 仓库地址仅支持 http/https 协议")
        _ensure_allowed(Path(raw))
        return raw
    if _is_url(raw) or "://" in raw:
        raise SourceAccessError("仅 git 类型数据源支持 URL 地址")
    _ensure_allowed(Path(raw))
    return raw


def _check_clone_size(cache_dir: Path) -> None:
    max_bytes = int(os.environ.get("GIT_CLONE_MAX_BYTES", str(500 * 1024 * 1024)))
    total = 0
    for item in cache_dir.rglob("*"):
        if item.is_file() and not item.is_symlink():
            total += item.stat().st_size
            if total > max_bytes:
                raise SourceAccessError("仓库体积超过限制")


def resolve_git_commit(repo_path: Path, ref: str | None) -> str:
    target = str(ref or "HEAD").strip()
    if not target or (not _SHA_RE.match(target) and "/" in target and " " in target):
        raise SourceAccessError(f"非法 Git 版本引用: {target!r}")
    if target != "HEAD" and not target.startswith(("refs/", "origin/")) and not re.match(
        r"^[0-9A-Za-z._/#-]+$", target
    ):
        raise SourceAccessError(f"非法 Git 版本引用: {target!r}")
    try:
        return _run_git(["-C", str(repo_path), "rev-parse", "--verify", f"{target}^{{commit}}"])
    except subprocess.SubprocessError as exc:
        raise SourceAccessError(f"Git commit 不存在: {target}") from exc


def validate_source_key(source_key: str) -> str:
    key = str(source_key or "").strip()
    if key in {".", ".."} or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", key):
        raise SourceAccessError(
            "source_key 非法：仅允许字母/数字/下划线/中划线，且不能为 . 或 .."
        )
    return key


def _prepare_repo(location: str, cache_dir: Path) -> Path:
    if _is_url(location) or "://" in location:
        try:
            safe_location = _validate_git_allowed_host(location)
        except UnsafeUrlError as exc:
            raise SourceAccessError(str(exc)) from exc
        cache_dir.mkdir(parents=True, exist_ok=True)
        if (cache_dir / "HEAD").exists() or (cache_dir / ".git").exists():
            try:
                _run_git(
                    [
                        "-c",
                        "http.followRedirects=false",
                        "-C",
                        str(cache_dir),
                        "fetch",
                        "--all",
                        "--tags",
                        "--prune",
                    ]
                )
            except subprocess.SubprocessError:
                pass
        else:
            if cache_dir.exists():
                shutil.rmtree(cache_dir, ignore_errors=True)
            try:
                _run_git(
                    [
                        "-c",
                        "http.followRedirects=false",
                        "clone",
                        "--no-checkout",
                        "--quiet",
                        "--",
                        safe_location,
                        str(cache_dir),
                    ]
                )
            except subprocess.SubprocessError as exc:
                from reqradar.kernel.redaction import redact_location

                shutil.rmtree(cache_dir, ignore_errors=True)
                raise SourceAccessError(
                    f"Git 仓库克隆失败: {redact_location(location)}"
                ) from exc
        try:
            _check_clone_size(cache_dir)
        except SourceAccessError:
            shutil.rmtree(cache_dir, ignore_errors=True)
            raise
        return cache_dir
    path = _ensure_allowed(Path(location))
    if not path.exists():
        raise SourceAccessError(f"数据源路径不存在: {path}")
    return path


def _archive_commit(repo_path: Path, commit: str, dest_dir: Path) -> None:
    timeout = max(5.0, float(os.environ.get("GIT_CLONE_TIMEOUT_SECONDS", "120")))
    max_bytes = int(os.environ.get("GIT_CLONE_MAX_BYTES", str(500 * 1024 * 1024)))
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix="rr-archive-", suffix=".tar", dir=str(dest_dir.parent), delete=False
        ) as tmp:
            tmp_path = Path(tmp.name)
            env = dict(os.environ)
            env["GIT_TERMINAL_PROMPT"] = "0"
            env["GIT_ALLOW_PROTOCOL"] = "http:https"
            try:
                subprocess.run(
                    ["git", "-C", str(repo_path), "archive", "--format=tar", commit],
                    stdout=tmp,
                    stderr=subprocess.PIPE,
                    timeout=timeout,
                    check=True,
                    env=env,
                )
            except subprocess.TimeoutExpired as exc:
                raise SourceAccessError(f"Git archive 超时（>{timeout:.0f}s）") from exc
            except subprocess.SubprocessError as exc:
                raise SourceAccessError("Git archive 失败") from exc
        if tmp_path.stat().st_size > max_bytes:
            raise SourceAccessError("仓库归档体积超过限制")
        with tarfile.open(tmp_path, mode="r:") as archive:
            members = archive.getmembers()
            extracted_size = sum(member.size for member in members if member.isfile())
            if extracted_size > max_bytes:
                raise SourceAccessError("仓库解压体积超过限制")
            # Python >=3.12 使用 data filter 拒绝危险成员（路径穿越/越界链接/设备文件）
            archive.extractall(dest_dir, filter="data")
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def materialize_source(
    *,
    source_key: str,
    source_type: str,
    location: str | None,
    pinned_commit: str | None = None,
    branch: str | None = None,
    cache_root: Path | None = None,
    work_root: Path | None = None,
) -> dict:
    """按固定 commit 物化只读工作目录（同步执行；调用方负责 cleanup_source_tree）。"""
    if source_type not in {"git", "local", "upload"}:
        raise SourceAccessError(f"不支持的数据源类型: {source_type}")
    location = validate_source_location(source_type, location)
    validate_source_key(source_key)
    if work_root is not None:
        work_root.mkdir(parents=True, exist_ok=True)
    temp_root = Path(
        tempfile.mkdtemp(prefix=f"rr-src-{source_key}-", dir=str(work_root) if work_root else None)
    )
    try:
        # 未显式指定缓存目录时放入本次临时目录，随 cleanup_source_tree 一起清理；
        # 显式缓存目录（测试/调用方）仍在 temp_root 外由调用方管理。
        cache_base = cache_root if cache_root is not None else (temp_root / "source-cache")
        cache_base = cache_base.expanduser().resolve()
        cache_base.mkdir(parents=True, exist_ok=True)
        cache_name = f"{source_key}-{hashlib.sha256(location.encode('utf-8')).hexdigest()[:12]}"
        cache_dir = (cache_base / cache_name).resolve()
        if cache_dir.parent != cache_base:
            raise SourceAccessError("非法缓存目录")
        if source_type == "git" or (
            source_type in {"local", "upload"}
            and not _is_url(location)
            and (Path(location) / ".git").exists()
        ):
            repo_path = _prepare_repo(location, cache_dir)
            commit = resolve_git_commit(repo_path, pinned_commit or branch)
            work_dir = temp_root / "tree"
            _archive_commit(repo_path, commit, work_dir)
            return {
                "work_dir": work_dir,
                "commit": commit,
                "git_repo_path": str(repo_path),
                "_temp_root": temp_root,
            }
        if _is_url(location):
            raise SourceAccessError("仅 git 类型数据源支持 URL 地址")
        source_path = _ensure_allowed(Path(location))
        work_dir = temp_root / "tree"
        shutil.copytree(source_path, work_dir, ignore=_DEFAULT_IGNORE)
        return {
            "work_dir": work_dir,
            "commit": None,
            "git_repo_path": None,
            "_temp_root": temp_root,
        }
    except Exception:
        shutil.rmtree(temp_root, ignore_errors=True)
        raise


def cleanup_source_tree(materialized: dict) -> None:
    temp_root = materialized.get("_temp_root")
    if temp_root:
        shutil.rmtree(str(temp_root), ignore_errors=True)


@contextmanager
def materialized_source(
    *,
    source_key: str,
    source_type: str,
    location: str | None,
    pinned_commit: str | None = None,
    branch: str | None = None,
    cache_root: Path | None = None,
    work_root: Path | None = None,
) -> Iterator[dict]:
    """按固定 commit 物化只读工作目录，退出时清理临时目录。"""
    materialized = materialize_source(
        source_key=source_key,
        source_type=source_type,
        location=location,
        pinned_commit=pinned_commit,
        branch=branch,
        cache_root=cache_root,
        work_root=work_root,
    )
    try:
        yield materialized
    finally:
        cleanup_source_tree(materialized)
