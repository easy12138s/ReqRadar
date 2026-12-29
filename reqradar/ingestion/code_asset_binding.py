"""研发资产代码引用规范化、校验与待复核状态计算。"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from reqradar.kernel.models import CodeModule

_STR_FIELDS = ("code_module_id", "file_path", "content_hash", "git_commit")


def _clean_path(value: Any) -> str:
    text = str(value or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.strip("/")


def _clean_line(value: Any, name: str) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise ValueError(f"code_ref.{name} 必须为非负整数")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"code_ref.{name} 必须为非负整数") from exc
    if number < 0:
        raise ValueError(f"code_ref.{name} 必须为非负整数")
    return number


def normalize_code_ref(raw: Any) -> dict[str, Any]:
    """规范化 code_ref；不丢弃调用方扩展字段，缺字段时允许不完整绑定。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("code_ref 必须为对象")
    out = dict(raw)
    for key in _STR_FIELDS:
        value = out.get(key)
        if value not in (None, ""):
            if key == "file_path":
                out[key] = _clean_path(value)
            else:
                out[key] = str(value).strip()
        elif key in out:
            out.pop(key, None)
    for key in ("line_start", "line_end"):
        cleaned = _clean_line(out.get(key), key)
        if cleaned is None:
            out.pop(key, None)
        else:
            out[key] = cleaned
    if (
        out.get("line_start") is not None
        and out.get("line_end") is not None
        and out["line_start"] > out["line_end"]
    ):
        raise ValueError("code_ref.line_start 不能大于 line_end")
    return out


def _parse_uuid(value: Any) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError(f"code_module_id 无效: {value!r}") from exc


def enrich_code_ref(session: Session, project_id: uuid.UUID, raw: Any) -> dict[str, Any]:
    """规范化并校验同项目 code_module_id；存在模块时补齐缺失定位字段。"""
    ref = normalize_code_ref(raw)
    module_id = ref.get("code_module_id")
    if not module_id:
        return ref
    mid = _parse_uuid(module_id)
    module = session.get(CodeModule, mid)
    if module is None or module.project_id != project_id:
        raise ValueError(f"code_module_id 不存在或不属于当前项目: {module_id}")
    ref["code_module_id"] = str(module.id)
    ref.setdefault("file_path", module.file_path)
    ref.setdefault("line_start", module.line_start)
    if module.line_end is not None:
        ref.setdefault("line_end", module.line_end)
    if module.content_hash:
        ref.setdefault("content_hash", module.content_hash)
    return ref


def _paths_match(module_path: str, ref_path: str) -> bool:
    left = _clean_path(module_path)
    right = _clean_path(ref_path)
    if not left or not right:
        return False
    return left == right or left.endswith("/" + right) or right.endswith("/" + left)


def _line_matches(module: CodeModule, ref: dict[str, Any]) -> bool:
    start = ref.get("line_start")
    if start is None:
        return True
    end = module.line_end if module.line_end is not None else module.line_start
    return int(module.line_start) <= int(start) <= int(end)


def resolve_module_for_ref(
    session: Session, project_id: uuid.UUID, ref: dict[str, Any]
) -> CodeModule | None:
    module_id = ref.get("code_module_id")
    if module_id:
        try:
            mid = uuid.UUID(str(module_id))
        except (ValueError, TypeError, AttributeError):
            return None
        module = session.get(CodeModule, mid)
        if module is not None and module.project_id == project_id:
            return module
    file_path = ref.get("file_path")
    if not file_path:
        return None
    rows = list(
        session.execute(
            select(CodeModule).where(
                CodeModule.project_id == project_id,
                CodeModule.is_stale.is_(False),
            )
        )
        .scalars()
        .all()
    )
    matches = [
        module
        for module in rows
        if _paths_match(module.file_path, str(file_path)) and _line_matches(module, ref)
    ]
    if not matches:
        return None
    matches.sort(
        key=lambda m: (
            0 if _clean_path(m.file_path) == _clean_path(str(file_path)) else 1,
            (m.line_end or m.line_start) - m.line_start,
            str(m.id),
        )
    )
    return matches[0]


async def resolve_module_for_ref_async(
    session: Any, project_id: uuid.UUID, ref: dict[str, Any]
) -> CodeModule | None:
    """异步会话版本的 code_ref → CodeModule 解析。"""
    module_id = ref.get("code_module_id")
    if module_id:
        try:
            mid = uuid.UUID(str(module_id))
        except (ValueError, TypeError, AttributeError):
            mid = None
        if mid is not None:
            module = await session.get(CodeModule, mid)
            if module is not None and module.project_id == project_id:
                return module
    file_path = ref.get("file_path")
    if not file_path:
        return None
    rows = list(
        (
            await session.execute(
                select(CodeModule).where(
                    CodeModule.project_id == project_id,
                    CodeModule.is_stale.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    matches = [
        module
        for module in rows
        if _paths_match(module.file_path, str(file_path)) and _line_matches(module, ref)
    ]
    if not matches:
        return None
    matches.sort(
        key=lambda m: (
            0 if _clean_path(m.file_path) == _clean_path(str(file_path)) else 1,
            (m.line_end or m.line_start) - m.line_start,
            str(m.id),
        )
    )
    return matches[0]


def _module_summary(module: CodeModule | None, ref: dict[str, Any]) -> dict[str, Any] | None:
    if module is None:
        return {
            "code_module_id": ref.get("code_module_id"),
            "file_path": ref.get("file_path"),
            "line_start": ref.get("line_start"),
            "line_end": ref.get("line_end"),
        }
    return {
        "code_module_id": str(module.id),
        "module_type": module.module_type,
        "qualified_name": module.qualified_name,
        "short_name": module.short_name,
        "file_path": module.file_path,
        "line_start": module.line_start,
        "line_end": module.line_end,
    }


def compute_asset_binding_state(
    session: Session, project_id: uuid.UUID, raw_ref: Any
) -> dict[str, Any]:
    """计算单个资产代码绑定状态。不完整引用/无引用不判 stale。"""
    try:
        ref = normalize_code_ref(raw_ref)
    except ValueError as exc:
        return {"status": "unverified", "stale": False, "reason": str(exc), "code_ref": {}}
    if not ref:
        return {"status": "unbound", "stale": False, "reason": "missing_code_ref", "code_ref": {}}
    complete = bool(ref.get("content_hash") and (ref.get("code_module_id") or ref.get("file_path")))
    if not complete:
        return {
            "status": "unverified",
            "stale": False,
            "reason": "incomplete_code_ref",
            "code_ref": ref,
        }
    module = resolve_module_for_ref(session, project_id, ref)
    if module is None:
        return {
            "status": "stale",
            "stale": True,
            "reason": "code_module_not_found",
            "code_ref": ref,
            "code_module": _module_summary(None, ref),
            "git_commit": ref.get("git_commit"),
        }
    if module.is_stale:
        return {
            "status": "stale",
            "stale": True,
            "reason": "code_module_stale",
            "code_ref": ref,
            "code_module": _module_summary(module, ref),
            "git_commit": ref.get("git_commit"),
        }
    if module.content_hash and module.content_hash != ref.get("content_hash"):
        return {
            "status": "stale",
            "stale": True,
            "reason": "content_hash_mismatch",
            "code_ref": ref,
            "code_module": _module_summary(module, ref),
            "git_commit": ref.get("git_commit"),
        }
    return {
        "status": "active",
        "stale": False,
        "reason": "",
        "code_ref": ref,
        "code_module": _module_summary(module, ref),
        "git_commit": ref.get("git_commit"),
    }


def compute_asset_binding_states(
    session: Session, project_id: uuid.UUID, refs: list[Any]
) -> list[dict[str, Any]]:
    return [compute_asset_binding_state(session, project_id, ref) for ref in refs]
