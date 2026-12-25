"""代码依赖提取与解析（Python 优先，其他语言保留 module 级 import）。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from reqradar.ingestion.parsers.code_parser import CodeModuleData

DEPENDENCY_RULE_VERSION = "deps-v1"

_PY_BUILTINS = frozenset(
    {
        "abs",
        "all",
        "any",
        "bool",
        "dict",
        "enumerate",
        "filter",
        "float",
        "format",
        "getattr",
        "hasattr",
        "int",
        "isinstance",
        "issubclass",
        "iter",
        "len",
        "list",
        "map",
        "max",
        "min",
        "next",
        "object",
        "open",
        "print",
        "range",
        "repr",
        "round",
        "set",
        "setattr",
        "sorted",
        "str",
        "sum",
        "super",
        "tuple",
        "type",
        "vars",
        "zip",
    }
)


@dataclass
class DependencyResolution:
    rows: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)


def _dotted_from_rel(rel_path: str) -> str:
    p = PurePosixPath(rel_path)
    parts = list(p.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _resolve_relative_import(current_rel: str, import_path: str) -> list[str]:
    dots = len(import_path) - len(import_path.lstrip("."))
    rest = import_path[dots:]
    parts = list(PurePosixPath(current_rel).parent.parts)
    if dots > 1:
        parts = parts[: max(0, len(parts) - (dots - 1))]
    if rest:
        parts.extend(rest.split("."))
    return parts


def extract_dependencies(items: list[dict[str, Any]]) -> DependencyResolution:
    """根据解析后的 CodeModule 计划生成依赖边候选（不写库）。

    items 每项需包含: id(UUID), module(CodeModuleData), rel_path(仓库相对路径)。
    """
    module_item_by_file: dict[str, dict[str, Any]] = {}
    dotted_to_file: dict[str, str] = {}
    short_to_files: dict[str, list[str]] = defaultdict(list)
    symbols_by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    symbol_by_file_name: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    global_symbol_index: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)

    for item in items:
        mod: CodeModuleData = item["module"]
        rel = str(item.get("rel_path") or "")
        if not rel:
            continue
        if mod.module_type == "module":
            module_item_by_file[rel] = item
            dotted = _dotted_from_rel(rel)
            dotted_to_file[dotted] = rel
            stem = PurePosixPath(rel).stem
            short_to_files[stem].append(rel)
        else:
            symbols_by_file[rel].append(item)
            symbol_by_file_name[(rel, mod.short_name)].append(item)
            global_symbol_index[mod.short_name].append((rel, item))

    # 同名文件只在唯一时做短名回退，避免误连
    unique_short_to_file = {
        name: files[0] for name, files in short_to_files.items() if len(files) == 1
    }

    def resolve_dotted(current_rel: str, import_path: str) -> str | None:
        if import_path.startswith("."):
            parts = _resolve_relative_import(current_rel, import_path)
            candidate = ".".join(parts)
            if candidate in dotted_to_file:
                return dotted_to_file[candidate]
            rel_candidate = "/".join(parts) + ".py"
            if rel_candidate in module_item_by_file:
                return rel_candidate
            return None
        if import_path in dotted_to_file:
            return dotted_to_file[import_path]
        suffix_matches = [
            rel for dotted, rel in dotted_to_file.items() if dotted.endswith("." + import_path)
        ]
        if len(suffix_matches) == 1:
            return suffix_matches[0]
        last = import_path.split(".")[-1]
        return unique_short_to_file.get(last)

    def imported_target_files(current_rel: str) -> list[str]:
        module_item = module_item_by_file.get(current_rel)
        if module_item is None:
            return []
        imports = list(module_item["module"].imports or [])
        return [f for imp in imports if (f := resolve_dotted(current_rel, imp)) and f != current_rel]

    edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    unresolved = 0
    resolved = 0

    def add_edge(
        source_id: str,
        target_id: str,
        dep_type: str,
        confidence: float,
        evidence: dict[str, Any],
    ) -> None:
        if source_id == target_id:
            return
        key = (source_id, target_id, dep_type)
        existing = edges.get(key)
        if existing is None or confidence > existing["confidence"]:
            edges[key] = {
                "source_module_id": source_id,
                "target_module_id": target_id,
                "dep_type": dep_type,
                "confidence": confidence,
                "evidence": evidence,
                "rule_version": DEPENDENCY_RULE_VERSION,
            }

    for item in items:
        mod: CodeModuleData = item["module"]
        rel_raw = str(item.get("rel_path") or "")
        if not rel_raw:
            continue
        source_id = str(item["id"])
        is_python = rel_raw.endswith(".py")
        line = int(mod.line_start or 0)

        # 1) module → module import
        if mod.module_type == "module":
            for imp in mod.imports or []:
                target_rel = resolve_dotted(rel_raw, imp) if is_python else _resolve_other_import(
                    imp, module_item_by_file, unique_short_to_file
                )
                target_item = module_item_by_file.get(target_rel) if target_rel else None
                if target_item is None:
                    unresolved += 1
                    continue
                resolved += 1
                add_edge(
                    source_id,
                    str(target_item["id"]),
                    "import",
                    0.85 if is_python else 0.65,
                    {
                        "kind": "import",
                        "import": imp,
                        "source_file": rel_raw,
                        "target_file": target_rel,
                        "line": line,
                    },
                )

        if not is_python:
            continue

        # 2) class → base class inherits
        for base in mod.bases or []:
            base_name = base.split(".")[-1].strip()
            if not base_name:
                continue
            target_item = None
            for candidate in symbols_by_file.get(rel_raw, []):
                if candidate["module"].short_name == base_name and candidate["module"].module_type == "class":
                    target_item = candidate
                    break
            if target_item is None:
                for imp_file in imported_target_files(rel_raw):
                    matches = [
                        s
                        for s in symbol_by_file_name.get((imp_file, base_name), [])
                        if s["module"].module_type == "class"
                    ]
                    if matches:
                        target_item = matches[0]
                        break
            if target_item is None:
                unresolved += 1
                continue
            resolved += 1
            add_edge(
                source_id,
                str(target_item["id"]),
                "inherit",
                0.85,
                {
                    "kind": "inherit",
                    "base": base,
                    "source_file": rel_raw,
                    "target_file": target_item.get("rel_path"),
                    "line": line,
                },
            )

        # 3) function/method calls
        imported_files = imported_target_files(rel_raw)
        for call in mod.calls or []:
            raw_call = call.strip()
            if not raw_call:
                continue
            if raw_call.startswith(("self.", "cls.")):
                raw_call = raw_call.split(".", 1)[1]
            call_name = raw_call.split(".")[-1]
            if not call_name or call_name in _PY_BUILTINS:
                continue
            target_item = None
            local_matches = [
                s
                for s in symbol_by_file_name.get((rel_raw, call_name), [])
                if s["module"].module_type in {"function", "method"}
            ]
            if local_matches:
                target_item = local_matches[0]
            if target_item is None:
                for imp_file in imported_files:
                    matches = [
                        s
                        for s in symbol_by_file_name.get((imp_file, call_name), [])
                        if s["module"].module_type in {"function", "method"}
                    ]
                    if matches:
                        target_item = matches[0]
                        break
            if target_item is None and len(call_name) >= 5:
                global_matches = [
                    (f, s)
                    for f, s in global_symbol_index.get(call_name, [])
                    if f != rel_raw and s["module"].module_type in {"function", "method"}
                ]
                if len(global_matches) == 1:
                    target_item = global_matches[0][1]
            if target_item is None:
                unresolved += 1
                continue
            resolved += 1
            add_edge(
                source_id,
                str(target_item["id"]),
                "call",
                0.75 if "." not in call else 0.7,
                {
                    "kind": "call",
                    "call": call,
                    "source_file": rel_raw,
                    "target_file": target_item.get("rel_path"),
                    "line": line,
                },
            )

    rows = list(edges.values())
    return DependencyResolution(
        rows=rows,
        stats={
            "edges": len(rows),
            "resolved_refs": resolved,
            "unresolved_refs": unresolved,
            "rule_version": DEPENDENCY_RULE_VERSION,
        },
    )


def _resolve_other_import(
    import_path: str,
    module_item_by_file: dict[str, dict[str, Any]],
    unique_short_to_file: dict[str, str],
) -> str | None:
    clean = import_path.strip().strip("\"'").lstrip("./")
    rel = clean if clean.endswith(".py") else f"{clean}.py"
    if rel in module_item_by_file:
        return rel
    for candidate in (clean, rel):
        if candidate in module_item_by_file:
            return candidate
    last = clean.split("/")[-1].split(".")[-1]
    if last in unique_short_to_file:
        return unique_short_to_file[last]
    matches = [p for p in module_item_by_file if p.endswith(f"/{last}.py") or p == f"{last}.py"]
    return matches[0] if len(matches) == 1 else None
