#!/usr/bin/env python3
"""MemLake -> ReqRadar 知识数据一次性导入脚本。

从旧 MemLake 数据库（通常是备份恢复出的 staging 库）读取知识节点、节点向量和
AGE 图关系，映射到 ReqRadar 的 knowledge schema 与 reqradar_knowledge 图。

默认 scope=his：只导入「中方诊药云系统」及其绑定项目下的活跃有效节点：
- status=approved 且 is_deleted=false
- 通过 ReqRadar 注册表属性校验（无效节点跳过并在报告中列出）
- 默认复用旧库 1024 维 Qwen3-Embedding-0.6B 向量（profile_id=knowledge_default）

用法：
  python scripts/import_memlake.py \\
    --project-id <ReqRadar项目UUID> \\
    --source-dsn postgresql://reqradar:reqradar_dev@127.0.0.1:25432/memlake_staging \\
    --target-dsn postgresql://reqradar:reqradar_dev@127.0.0.1:25432/reqradar \\
    --dry-run

确认报告后把 --dry-run 改为 --execute。目标项目必须已存在且尚无知识节点/图顶点；
脚本在单个事务内写入，失败自动回滚。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from reqradar.knowledge_svc.knowledge.schema import (  # noqa: E402
    SchemaValidationError,
    validate_edge_endpoints,
    validate_node,
)


def _normalize_dsn(dsn: str) -> str:
    return (
        dsn.replace("postgresql+psycopg_async://", "postgresql://")
        .replace("postgresql+asyncpg://", "postgresql://")
        .replace("postgres://", "postgresql://")
    )


def _default_source_dsn() -> str:
    return (
        os.environ.get("MEMLAKE_SOURCE_DATABASE_URL")
        or "postgresql://reqradar:reqradar_dev@127.0.0.1:25432/memlake_staging"
    )


def _default_target_dsn() -> str:
    return (
        os.environ.get("KNOWLEDGE_ADMIN_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or "postgresql://reqradar:reqradar_dev@127.0.0.1:25432/reqradar"
    )


def _as_object(value: Any, *, field: str, node_id: str) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"节点 {node_id} 的 {field} 不是 JSON object: {type(value).__name__}")


def _as_list(value: Any, *, field: str, node_id: str) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        parsed = json.loads(value)
        if isinstance(parsed, list):
            return parsed
    raise ValueError(f"节点 {node_id} 的 {field} 不是 JSON array: {type(value).__name__}")


def _normalize_created_at(value: Any) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    raise ValueError(f"无法解析 created_at: {value!r}")


def _resolve_source_system(cur: Any, system_name: str) -> str:
    cur.execute("SELECT id::text FROM public.system WHERE name = %s", (system_name,))
    row = cur.fetchone()
    if not row:
        cur.execute("SELECT id::text, name FROM public.system ORDER BY name")
        available = [f"{r[1]} ({r[0]})" for r in cur.fetchall()]
        raise SystemExit(f"源库未找到 system: {system_name!r}，可用: {available}")
    return str(row[0])


def _load_source_nodes(cur: Any, *, scope: str, system_id: str | None) -> list[dict[str, Any]]:
    base_sql = """
        SELECT id::text, project_id::text, system_id::text, requirement_key, type,
               title, content, properties, tags, source, status, is_deleted,
               version, created_by, created_at
        FROM public.knowledge_node
    """
    params: tuple[Any, ...] = ()
    if scope == "his":
        assert system_id is not None
        base_sql += """
            WHERE (
                system_id = %s
                OR project_id IN (
                    SELECT project_id FROM public.system_project WHERE system_id = %s
                )
            )
        """
        params = (system_id, system_id)
    base_sql += " ORDER BY created_at, id"
    cur.execute(base_sql, params)
    rows = []
    for row in cur.fetchall():
        (
            node_id,
            project_id,
            node_system_id,
            requirement_key,
            node_type,
            title,
            content,
            properties,
            tags,
            source,
            status,
            is_deleted,
            version,
            created_by,
            created_at,
        ) = row
        rows.append(
            {
                "id": str(node_id),
                "project_id": None if project_id is None else str(project_id),
                "system_id": None if node_system_id is None else str(node_system_id),
                "requirement_key": requirement_key,
                "type": node_type,
                "title": title,
                "content": content,
                "properties": _as_object(properties, field="properties", node_id=str(node_id)),
                "tags": _as_list(tags, field="tags", node_id=str(node_id)),
                "source": _as_object(source, field="source", node_id=str(node_id)),
                "status": status,
                "is_deleted": bool(is_deleted),
                "version": int(version or 1),
                "created_by": created_by or "system:memlake-import",
                "created_at": _normalize_created_at(created_at),
            }
        )
    return rows


def _select_nodes(
    rows: list[dict[str, Any]],
    *,
    system_id: str | None,
    system_name: str | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    skipped: dict[str, list[dict[str, str]]] = {
        "not_active": [],
        "invalid_schema": [],
        "invalid_payload": [],
    }
    for row in rows:
        if row["status"] != "approved" or row["is_deleted"]:
            skipped["not_active"].append(
                {"id": row["id"], "type": row["type"], "status": row["status"]}
            )
            continue
        try:
            validate_node(row["type"], row["properties"])
        except SchemaValidationError as exc:
            skipped["invalid_schema"].append(
                {"id": row["id"], "type": row["type"], "reason": str(exc)}
            )
            continue
        except Exception as exc:  # noqa: BLE001
            skipped["invalid_payload"].append(
                {"id": row["id"], "type": row["type"], "reason": str(exc)}
            )
            continue

        source = dict(row["source"])
        source.setdefault("migrated_from", "memlake")
        if system_id is not None:
            source.setdefault("memlake_system_id", system_id)
        if system_name is not None:
            source.setdefault("memlake_system_name", system_name)
        if row["system_id"] is not None:
            source.setdefault("memlake_system_id", row["system_id"])
        if row["project_id"] is not None:
            source.setdefault("memlake_project_id", row["project_id"])
        row["source"] = source
        selected.append(row)

    # 目标表唯一约束 (project_id, requirement_key) 要求同一项目内键唯一；
    # 若源数据存在重复业务键，保留首条，其余追加 -dupN 后缀并记录。
    remapped: list[dict[str, str]] = []
    seen_keys: dict[str, int] = {}
    for row in selected:
        key = row["requirement_key"]
        if not key:
            continue
        count = seen_keys.get(key, 0) + 1
        seen_keys[key] = count
        if count == 1:
            continue
        suffix = f"-dup{count}"
        candidate = f"{key[: 64 - len(suffix)]}{suffix}"
        serial = count
        while candidate in seen_keys:
            serial += 1
            suffix = f"-dup{serial}"
            candidate = f"{key[: 64 - len(suffix)]}{suffix}"
        seen_keys[candidate] = 1
        row["requirement_key"] = candidate
        remapped.append({"id": row["id"], "old_key": key, "new_key": candidate})

    by_type: dict[str, int] = defaultdict(int)
    for row in selected:
        by_type[row["type"]] += 1

    report = {
        "source_rows_in_scope": len(rows),
        "selected": len(selected),
        "selected_by_type": dict(sorted(by_type.items())),
        "skipped": {
            "not_active": len(skipped["not_active"]),
            "invalid_schema": len(skipped["invalid_schema"]),
            "invalid_payload": len(skipped["invalid_payload"]),
        },
        "skipped_invalid_examples": skipped["invalid_schema"][:10],
        "requirement_key_remapped": remapped,
    }
    return selected, report


def _load_source_embeddings(
    cur: Any, selected_ids: list[str]
) -> tuple[list[tuple[str, str, str, str]], dict[str, Any]]:
    if not selected_ids:
        return [], {"selected": 0}
    selected_uuids = [uuid.UUID(i) for i in selected_ids]
    cur.execute(
        """
        SELECT id::text, node_id::text, facet, content_vector::text
        FROM public.node_embedding
        WHERE node_id = ANY(%s) AND content_vector IS NOT NULL
        ORDER BY node_id, facet
        """,
        (selected_uuids,),
    )
    rows = [(str(r[0]), str(r[1]), str(r[2]), str(r[3])) for r in cur.fetchall()]
    missing_nodes = len(set(selected_ids) - {r[1] for r in rows})
    by_facet: dict[str, int] = defaultdict(int)
    for r in rows:
        by_facet[r[2]] += 1
    return rows, {
        "selected": len(rows),
        "nodes_without_embedding": missing_nodes,
        "by_facet": dict(sorted(by_facet.items())),
    }


def _load_source_vector_info(source_cur: Any, selected_ids: list[str]) -> dict[str, Any]:
    source_cur.execute(
        "SELECT signature FROM public.embedding_state ORDER BY detected_at DESC LIMIT 1"
    )
    row = source_cur.fetchone()
    source_sig = str(row[0]) if row else None

    dims: list[int] = []
    if selected_ids:
        source_cur.execute(
            """
            SELECT DISTINCT vector_dims(content_vector)::int
            FROM public.node_embedding
            WHERE node_id = ANY(%s) AND content_vector IS NOT NULL
            """,
            ([uuid.UUID(i) for i in selected_ids],),
        )
        dims = sorted(int(r[0]) for r in source_cur.fetchall() if r[0] is not None)
    return {"source_signature": source_sig, "source_dimensions": dims}


def _check_vector_compatibility(source_info: dict[str, Any], target_cur: Any) -> dict[str, Any]:
    target_cur.execute(
        """
        SELECT signature, model, dimension
        FROM knowledge.embedding_state
        ORDER BY detected_at DESC
        LIMIT 1
        """
    )
    trow = target_cur.fetchone()
    target_sig = str(trow[0]) if trow else None
    target_model = str(trow[1]) if trow and trow[1] else None
    target_dim = int(trow[2]) if trow and trow[2] else None

    source_sig = source_info["source_signature"]
    dims = source_info["source_dimensions"]

    compatible = True
    if dims and target_dim is not None and any(d != target_dim for d in dims):
        compatible = False
    if source_sig and target_sig:
        model_ok = (target_model is not None and target_model in source_sig) or (
            source_sig in target_sig
        )
        if not model_ok:
            compatible = False
    return {
        "source_signature": source_sig,
        "target_signature": target_sig,
        "target_model": target_model,
        "target_dimension": target_dim,
        "source_dimensions": dims,
        "compatible": compatible,
    }


def _load_source_edges(
    cur: Any, selected_by_id: dict[str, dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cur.execute(
        "SELECT id::text, properties::text::jsonb->>'id' FROM mem_lake_graph._ag_label_vertex"
    )
    gid_to_nid = {str(gid): (None if nid is None else str(nid)) for gid, nid in cur.fetchall()}

    cur.execute(
        """
        SELECT c.relname
        FROM pg_inherits i
        JOIN pg_class c ON c.oid = i.inhrelid
        JOIN pg_class p ON p.oid = i.inhparent
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'mem_lake_graph'
          AND p.relname = '_ag_label_edge'
          AND c.relname <> '_ag_label_edge'
        ORDER BY c.relname
        """
    )
    edge_labels = [str(r[0]) for r in cur.fetchall()]

    selected_ids = set(selected_by_id)
    edges: list[dict[str, Any]] = []
    skipped_out_of_scope = 0
    skipped_unsupported = 0
    invalid_registry: list[dict[str, Any]] = []
    cross_original_project = 0

    for label in edge_labels:
        cur.execute(
            f"SELECT start_id::text, end_id::text, properties::text::jsonb "
            f'FROM mem_lake_graph."{label}"'
        )
        for start_gid, end_gid, props in cur.fetchall():
            from_id = gid_to_nid.get(str(start_gid))
            to_id = gid_to_nid.get(str(end_gid))
            if from_id not in selected_ids or to_id not in selected_ids:
                skipped_out_of_scope += 1
                continue
            edge_props = (
                props
                if isinstance(props, dict)
                else _as_object(props, field="edge.properties", node_id=f"{from_id}->{to_id}")
            )
            from_node = selected_by_id[from_id]
            to_node = selected_by_id[to_id]
            try:
                validate_edge_endpoints(label, from_node["type"], to_node["type"])
                valid_for_registry = True
            except SchemaValidationError as exc:
                valid_for_registry = False
                invalid_registry.append(
                    {
                        "edge_type": label,
                        "from_id": from_id,
                        "to_id": to_id,
                        "from_type": from_node["type"],
                        "to_type": to_node["type"],
                        "reason": str(exc),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                valid_for_registry = False
                skipped_unsupported += 1
                invalid_registry.append(
                    {
                        "edge_type": label,
                        "from_id": from_id,
                        "to_id": to_id,
                        "from_type": from_node["type"],
                        "to_type": to_node["type"],
                        "reason": str(exc),
                    }
                )
                continue
            if from_node["project_id"] != to_node["project_id"]:
                cross_original_project += 1
            edges.append(
                {
                    "edge_type": label,
                    "from_id": from_id,
                    "to_id": to_id,
                    "properties": dict(edge_props),
                    "valid_for_registry": valid_for_registry,
                }
            )

    report = {
        "edge_labels": edge_labels,
        "candidates_in_scope": len(edges),
        "skipped_out_of_scope": skipped_out_of_scope,
        "cross_original_project": cross_original_project,
        "not_matching_registry_endpoints": len(invalid_registry),
        "invalid_endpoint_examples": invalid_registry[:10],
        "unsupported_edge_types": skipped_unsupported,
    }
    return edges, report


def _check_target_project(cur: Any, project_id: str, *, require_empty: bool) -> dict[str, Any]:
    cur.execute(
        "SELECT id::text, name, status, is_active FROM public.projects WHERE id = %s",
        (project_id,),
    )
    row = cur.fetchone()
    if not row:
        raise SystemExit(f"目标 ReqRadar 项目不存在: {project_id}")
    report = {"id": str(row[0]), "name": row[1], "status": row[2], "is_active": bool(row[3])}
    cur.execute(
        "SELECT count(*) FROM knowledge.knowledge_node WHERE project_id = %s", (project_id,)
    )
    existing_nodes = int(cur.fetchone()[0])
    cur.execute(
        """
        SELECT count(*) FROM reqradar_knowledge._ag_label_vertex
        WHERE properties::text::jsonb->>'project_id' = %s
        """,
        (project_id,),
    )
    existing_vertices = int(cur.fetchone()[0])
    report["existing_knowledge_nodes"] = existing_nodes
    report["existing_graph_vertices"] = existing_vertices
    if require_empty and (existing_nodes > 0 or existing_vertices > 0):
        raise SystemExit(
            f"目标项目已有知识数据（nodes={existing_nodes}, graph_vertices={existing_vertices}），"
            "请使用空项目或先清理后再导入"
        )
    return report


def _insert_nodes(cur: Any, nodes: list[dict[str, Any]], project_id: str) -> None:
    sql = """
        INSERT INTO knowledge.knowledge_node (
            id, project_id, requirement_key, type, title, content,
            properties, tags, source, quality, status, freshness,
            confidence_score, version, created_by, created_at, is_deleted
        ) VALUES (
            %s::uuid, %s::uuid, %s, %s, %s, %s,
            %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, %s, %s,
            %s, %s, %s, %s, %s
        )
    """
    rows = []
    for n in nodes:
        rows.append(
            (
                n["id"],
                project_id,
                n["requirement_key"],
                n["type"],
                n["title"],
                n["content"],
                json.dumps(n["properties"], ensure_ascii=False),
                json.dumps(n["tags"], ensure_ascii=False),
                json.dumps(n["source"], ensure_ascii=False),
                "{}",
                "approved",
                "active",
                1.0,
                n["version"],
                n["created_by"],
                n["created_at"],
                False,
            )
        )
    cur.executemany(sql, rows)


def _insert_embeddings(
    cur: Any, embeddings: list[tuple[str, str, str, str]], project_id: str
) -> None:
    if not embeddings:
        return
    # node_id 必须属于本次导入的目标项目（双保险，防止误写）
    cur.execute(
        "SELECT id::text FROM knowledge.knowledge_node WHERE project_id = %s",
        (project_id,),
    )
    allowed = {str(r[0]) for r in cur.fetchall()}
    rows = [
        (eid, node_id, facet, "knowledge_default", vector_text)
        for eid, node_id, facet, vector_text in embeddings
        if node_id in allowed
    ]
    cur.executemany(
        """
        INSERT INTO knowledge.node_embedding (id, node_id, facet, profile_id, content_vector)
        VALUES (%s::uuid, %s::uuid, %s, %s, %s::vector)
        """,
        rows,
    )


def _insert_graph(
    cur: Any,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    project_id: str,
) -> tuple[int, int]:
    by_type: dict[str, list[tuple[str]]] = defaultdict(list)
    for n in nodes:
        props = json.dumps(
            {
                "id": n["id"],
                "title": n["title"],
                "project_id": project_id,
            },
            ensure_ascii=False,
        )
        by_type[n["type"]].append((props,))
    for node_type, rows in by_type.items():
        sql = (
            f'INSERT INTO reqradar_knowledge."{node_type}" (properties) '
            f"VALUES (%s::ag_catalog.agtype)"
        )
        cur.executemany(sql, rows)

    cur.execute(
        """
        SELECT id::text, properties::text::jsonb->>'id'
        FROM reqradar_knowledge._ag_label_vertex
        WHERE properties::text::jsonb->>'project_id' = %s
        """,
        (project_id,),
    )
    nid_to_gid = {str(nid): str(gid) for gid, nid in cur.fetchall() if nid is not None}

    edges_by_type: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for e in edges:
        from_gid = nid_to_gid.get(e["from_id"])
        to_gid = nid_to_gid.get(e["to_id"])
        if from_gid is None or to_gid is None:
            raise RuntimeError(
                f"图顶点缺失，无法插入边: {e['from_id']} -> {e['to_id']} ({e['edge_type']})"
            )
        props = dict(e["properties"])
        props.setdefault("created_by", "system:memlake-import")
        props["project_id"] = project_id
        edges_by_type[e["edge_type"]].append(
            (from_gid, to_gid, json.dumps(props, ensure_ascii=False))
        )
    for edge_type, rows in edges_by_type.items():
        sql = (
            f'INSERT INTO reqradar_knowledge."{edge_type}" (start_id, end_id, properties) '
            "VALUES (%s::ag_catalog.graphid, %s::ag_catalog.graphid, %s::ag_catalog.agtype)"
        )
        cur.executemany(sql, rows)
    return sum(len(v) for v in by_type.values()), sum(len(v) for v in edges_by_type.values())


def main() -> int:
    parser = argparse.ArgumentParser(description="MemLake -> ReqRadar 知识数据导入")
    parser.add_argument("--source-dsn", default=_default_source_dsn())
    parser.add_argument("--target-dsn", default=_default_target_dsn())
    parser.add_argument("--project-id", required=True, help="目标 ReqRadar 项目 UUID")
    parser.add_argument("--scope", choices=["his", "all"], default="his")
    parser.add_argument("--system-name", default="中方诊药云系统")
    parser.add_argument(
        "--edge-mode",
        choices=["all", "valid"],
        default="all",
        help="all=导入范围内全部旧边；valid=仅导入符合 ReqRadar 注册表端点约束的边",
    )
    parser.add_argument(
        "--skip-vectors", action="store_true", help="不导入旧向量（后续可 reindex）"
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="只输出导入报告，不写目标库")
    mode.add_argument("--execute", action="store_true", help="实际写入目标库")
    args = parser.parse_args()

    try:
        project_id = str(uuid.UUID(args.project_id))
    except ValueError:
        raise SystemExit(f"--project-id 不是合法 UUID: {args.project_id}") from None

    source_dsn = _normalize_dsn(args.source_dsn)
    target_dsn = _normalize_dsn(args.target_dsn)

    import psycopg

    with psycopg.connect(source_dsn) as source_conn, source_conn.cursor() as source_cur:
        system_id: str | None = None
        system_name: str | None = None
        if args.scope == "his":
            system_id = _resolve_source_system(source_cur, args.system_name)
            system_name = args.system_name
        raw_nodes = _load_source_nodes(source_cur, scope=args.scope, system_id=system_id)
        selected_nodes, node_report = _select_nodes(
            raw_nodes, system_id=system_id, system_name=system_name
        )
        selected_by_id = {n["id"]: n for n in selected_nodes}
        selected_ids = list(selected_by_id)

        if args.skip_vectors:
            embeddings: list[tuple[str, str, str, str]] = []
            embedding_report: dict[str, Any] = {"skipped_by_option": True}
            source_vector_info: dict[str, Any] = {"skipped_by_option": True}
        else:
            source_vector_info = _load_source_vector_info(source_cur, selected_ids)
            embeddings, embedding_report = _load_source_embeddings(source_cur, selected_ids)

        source_edges, edge_report = _load_source_edges(source_cur, selected_by_id)
        edges = (
            source_edges
            if args.edge_mode == "all"
            else [e for e in source_edges if e["valid_for_registry"]]
        )

    # target 连接打开后再检查向量 profile 兼容性（需要 target 的 embedding_state）
    with psycopg.connect(target_dsn) as target_conn, target_conn.cursor() as target_cur:
        target_report = _check_target_project(target_cur, project_id, require_empty=args.execute)
        if args.skip_vectors:
            vector_compat: dict[str, Any] = {"skipped_by_option": True}
        else:
            vector_compat = _check_vector_compatibility(source_vector_info, target_cur)
            if not vector_compat["compatible"]:
                raise SystemExit(
                    "源库向量与目标 embedding profile 不兼容，请使用 --skip-vectors（导入后 reindex）"
                )

        summary = {
            "mode": "execute" if args.execute else "dry-run",
            "scope": args.scope,
            "system_id": system_id,
            "system_name": system_name,
            "project": target_report,
            "nodes": node_report,
            "vectors": {"compatibility": vector_compat, **embedding_report},
            "edges": {
                **edge_report,
                "to_import": len(edges),
                "edge_mode": args.edge_mode,
            },
        }

        if args.dry_run:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        t0 = datetime.now(UTC).isoformat()
        _insert_nodes(target_cur, selected_nodes, project_id)
        if not args.skip_vectors:
            _insert_embeddings(target_cur, embeddings, project_id)
        inserted_vertices, inserted_edges = _insert_graph(
            target_cur, selected_nodes, edges, project_id
        )
        target_conn.commit()

        target_cur.execute(
            "SELECT count(*) FROM knowledge.knowledge_node WHERE project_id = %s", (project_id,)
        )
        node_count = int(target_cur.fetchone()[0])
        target_cur.execute(
            """
            SELECT count(*) FROM knowledge.node_embedding e
            JOIN knowledge.knowledge_node n ON n.id = e.node_id
            WHERE n.project_id = %s
            """,
            (project_id,),
        )
        embedding_count = int(target_cur.fetchone()[0])
        target_cur.execute(
            """
            SELECT count(*) FROM knowledge.knowledge_node
            WHERE project_id = %s AND content_tsv IS NULL
            """,
            (project_id,),
        )
        tsv_missing = int(target_cur.fetchone()[0])

        summary["result"] = {
            "started_at": t0,
            "inserted_nodes": node_count,
            "inserted_vertices": inserted_vertices,
            "inserted_edges": inserted_edges,
            "inserted_embeddings": embedding_count,
            "nodes_with_null_content_tsv": tsv_missing,
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
