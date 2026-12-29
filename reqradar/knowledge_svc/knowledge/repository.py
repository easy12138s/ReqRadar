"""知识图谱 Repository：节点 CRUD + 边 CRUD + 事务性共写 + 审计。

职责边界：
- 仅封装"PG 关系表（knowledge_node）+ AGE 图（节点/边）+ 审计日志"在同一 AsyncSession
  事务内的原子写入。session 不 commit，由调用方（approval 模块或 gateway）控制提交。
- 节点写入前调用 schema.validate_node 校验类型与必填字段，不合规抛 SchemaValidationError。
- 边写入前调用 schema.validate_edge_type 校验类型。
- 向量生成委托给 EmbeddingClient，向量延迟生成策略由调用方决定（直接 approved 场景同步生成；
  审批流场景 generate_vector=False 延迟生成，由 reindex worker 后续补写）。
- 图操作委托给 GraphStore 抽象，AGEGraphStore 为 v1.0 实现。
- 审计写入委托给 audit.service.write_audit_log，与业务操作同事务。
- 项目隔离由应用层 validate_project_access + 检索侧 FilterSpec（project_id 过滤）实现，
  不做数据库行级隔离策略（部署连接用户为表 owner 会天然绕过；见 db/init.py 设计说明）。

设计权衡：
- 不在 repository 内 commit，保证审批流可整体回滚。
- get_node 返回 ORM 对象（而非 dict），保留懒加载与类型提示。
- 软删除（is_deleted=True + status=archived）替代物理删除，保留审计可追溯。
- update_node 不修改 type 字段（节点类型不可变更，避免图谱与关系表不一致）。
"""

import uuid
from typing import Any

from sqlalchemy import ColumnElement, Select, delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.audit.models import AuditLog
from reqradar.knowledge_svc.audit.service import write_audit_log
from reqradar.knowledge_svc.embedding.client import EmbeddingClient
from reqradar.knowledge_svc.errors import UserInputError
from reqradar.knowledge_svc.knowledge.embed import build_embed_facets
from reqradar.knowledge_svc.knowledge.graph_store import GraphStore
from reqradar.knowledge_svc.knowledge.models import KnowledgeNode, NodeEmbedding
from reqradar.knowledge_svc.knowledge.revisions import record_revision
from reqradar.knowledge_svc.knowledge.schema import (
    validate_attribution,
    validate_edge_type,
    validate_node,
)
from reqradar.knowledge_svc.search.filters import (
    FilterSpec,
    compile_sqlalchemy,
    node_active_approved,
)


class NodeNotFoundError(Exception):
    """节点不存在或已软删除时抛出。"""


class VersionConflictError(Exception):
    """乐观版本校验失败：提交时版本与执行时版本不一致。"""


def _graph_props(node: KnowledgeNode) -> dict[str, Any]:
    """构造 AGE 图节点属性：id/title/project_id（ReqRadar 以 project 为唯一范围）。"""
    return {
        "id": str(node.id),
        "title": node.title,
        "project_id": str(node.project_id),
    }


async def _node_write_audit_detail(session: AsyncSession, node: KnowledgeNode) -> dict[str, Any]:
    """构造节点创建审计 detail（create_node 与 batch_insert_requirements 共用）。

    vector_generated 判定基于 NodeEmbedding 记录存在性（检索主路径走
    node_embedding），而非列判空。
    """
    return {
        "node_type": node.type,
        "title": node.title,
        "version": node.version,
        "vector_generated": await node_has_embedding(session, node.id),
        "project_id": str(node.project_id),
    }


async def _embedding_scope_clauses() -> list[ColumnElement[bool]]:
    """当前 embedding 空间的过滤谓词：旧 profile/旧模型签名向量不得参与检索/就绪判定。"""
    from reqradar.knowledge_svc.config import get_settings
    from reqradar.knowledge_svc.embedding.consistency import get_active_embedding_signature

    settings = get_settings()
    signature = get_active_embedding_signature(settings)
    return [
        NodeEmbedding.profile_id == settings.EMBEDDING_PROFILE,
        NodeEmbedding.model_signature == signature,
    ]


async def node_has_embedding(session: AsyncSession, node_id: uuid.UUID) -> bool:
    """判断节点是否已有当前向量空间的 facet 向量记录。"""
    clauses = await _embedding_scope_clauses()
    result = await session.execute(
        select(NodeEmbedding.id)
        .where(
            NodeEmbedding.node_id == node_id,
            NodeEmbedding.content_vector.isnot(None),
            *clauses,
        )
        .limit(1)
    )
    return result.first() is not None


async def create_node(
    session: AsyncSession,
    *,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient | None,
    project_id: uuid.UUID,
    node_type: str,
    title: str,
    content: str,
    properties: dict[str, Any],
    tags: list[str] | None = None,
    source: dict[str, Any] | None = None,
    created_by: str,
    requirement_key: str | None = None,
    freshness: str = "active",
    confidence_score: float = 1.0,
    quality: dict[str, Any] | None = None,
    generate_vector: bool = True,
) -> KnowledgeNode:
    """创建知识节点（PG 表 + AGE 图节点 + 审计日志，事务性共写）。

    ReqRadar 适配：所有节点必须归属 project（project_id 必填）。
    流程：
    1. schema.validate_node 校验类型与必填字段
    2. 归属约束校验（project_required）
    3. 若 generate_vector 且 embedding_client 提供：写入 facet 多向量（node_embedding）
    4. INSERT knowledge_node（content_tsv 由触发器自动维护）
    5. 调用 graph_store.add_node 同步图节点
    6. write_audit_log 记录创建审计

    不 commit，由调用方控制事务。
    """
    from reqradar.knowledge_svc.application.governance import compute_governance_profile
    from reqradar.knowledge_svc.knowledge.registry import canonical_node_type

    node_type = canonical_node_type(node_type)
    validate_node(node_type, properties)
    validate_attribution(node_type, project_id=project_id)
    governance = compute_governance_profile(
        node_type=node_type,
        source=source or {},
        quality=quality or {},
        properties=properties,
    )

    node = KnowledgeNode(
        project_id=project_id,
        requirement_key=requirement_key,
        type=node_type,
        title=title,
        content=content,
        properties=properties,
        tags=tags or [],
        source=source or {},
        quality=quality or {},
        status="approved",
        freshness=freshness,
        provenance_type=governance["provenance_type"],
        trust_level=governance["trust_level"],
        impact_level=governance["impact_level"],
        confidence_score=confidence_score,
        version=1,
        created_by=created_by,
    )
    session.add(node)
    await session.flush()  # 触发 server_default 生成 id 与 created_at
    await record_revision(session, node, action="create", actor=created_by)

    # 多向量 facet 写入：generate_vector 必须提供 embedding_client 才可写。
    if generate_vector:
        if embedding_client is None:
            raise ValueError("generate_vector=True 时必须提供 embedding_client")
        await _store_facet_vectors(
            session,
            node_id=node.id,
            node_type=node_type,
            title=title,
            content=content,
            properties=properties,
            embedding_client=embedding_client,
        )

    # AGE 图节点：携带 id/project_id/title 供图查询过滤
    await graph_store.add_node(
        session,
        node_id=node.id,
        label=node_type,
        properties=_graph_props(node),
    )

    await write_audit_log(
        session,
        actor=created_by,
        action="write",
        target_type="node",
        target_id=node.id,
        project_id=project_id,
        detail=await _node_write_audit_detail(session, node),
    )

    return node


async def _write_facets_batch(
    session: AsyncSession,
    *,
    node_meta: list[tuple[uuid.UUID, str, str, str, dict[str, Any]]],
    embedding_client: EmbeddingClient,
) -> int:
    """批量写入多向量 facet（create_node/update_node/batch 系列共用实现）。

    node_meta 每项为 (node_id, node_type, title, content, properties)。所有节点的
    所有 facet 文本一次批量 embed（减少 HTTP 往返），写回 node_embedding 表，
    按 node_id 幂等（先删旧行再写）。返回写入的 facet 行数（全部空节点返回 0）。
    不 commit，由调用方事务控制。
    """
    all_texts: list[str] = []
    meta: list[tuple[uuid.UUID, str]] = []  # (node_id, facet_name)
    all_node_ids = {row[0] for row in node_meta}
    for node_id, node_type, title, content, props in node_meta:
        facets = build_embed_facets(node_type, title, content, props)
        for fname, ftext in facets.items():
            all_texts.append(ftext)
            meta.append((node_id, fname))

    # 无 facet 的节点也必须清掉旧向量（内容被清空后旧向量不应继续召回）。
    if not all_texts:
        if all_node_ids:
            await session.execute(
                delete(NodeEmbedding).where(NodeEmbedding.node_id.in_(all_node_ids))
            )
        return 0

    vectors = await embedding_client.embed(all_texts)
    # 幂等：先按节点批量删旧行，再插入新行（写入当前 profile + 模型签名）
    from reqradar.knowledge_svc.config import get_settings
    from reqradar.knowledge_svc.embedding.consistency import get_active_embedding_signature

    settings = get_settings()
    signature = get_active_embedding_signature(settings)
    await session.execute(delete(NodeEmbedding).where(NodeEmbedding.node_id.in_(all_node_ids)))
    for (node_id, fname), vec in zip(meta, vectors):
        session.add(
            NodeEmbedding(
                node_id=node_id,
                facet=fname,
                profile_id=settings.EMBEDDING_PROFILE,
                model_signature=signature,
                content_vector=vec,
            )
        )
    return len(meta)


async def _store_facet_vectors(
    session: AsyncSession,
    *,
    node_id: uuid.UUID,
    node_type: str,
    title: str,
    content: str,
    properties: dict[str, Any],
    embedding_client: EmbeddingClient,
) -> int:
    """写入单个节点的多向量 facet（32k 适配 D）。

    _write_facets_batch 的单节点封装（幂等：先清后写）。
    返回写入的 facet 行数（0 表示空节点不写）。
    """
    return await _write_facets_batch(
        session,
        node_meta=[(node_id, node_type, title, content, properties)],
        embedding_client=embedding_client,
    )


async def get_node(
    session: AsyncSession,
    node_id: uuid.UUID,
    include_deleted: bool = False,
    *,
    for_update: bool = False,
) -> KnowledgeNode:
    """按 id 查询节点。

    默认排除软删除节点（is_deleted=False）。include_deleted=True 返回含已删除。
    for_update=True 时加行锁（乐观版本校验/读改写场景，防并发静默覆盖）。
    不存在或已删除（且 include_deleted=False）抛 NodeNotFoundError。
    """
    stmt = select(KnowledgeNode).where(KnowledgeNode.id == node_id)
    if not include_deleted:
        stmt = stmt.where(KnowledgeNode.is_deleted == False)  # noqa: E712
    if for_update:
        stmt = stmt.with_for_update()
    result = await session.execute(stmt)
    node = result.scalar_one_or_none()
    if node is None:
        raise NodeNotFoundError(f"节点不存在或已删除: {node_id}")
    return node


async def delete_node_embeddings(session: AsyncSession, *, node_ids: list[uuid.UUID]) -> int:
    """删除指定节点的全部 facet 向量（不 commit）。

    用于“内容已更新、向量稍后异步补”的场景：先清掉旧向量，避免后台任务
    未完成/失败期间旧语义向量继续参与检索排序。
    """
    if not node_ids:
        return 0
    result = await session.execute(delete(NodeEmbedding).where(NodeEmbedding.node_id.in_(node_ids)))
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def get_node_ids_with_vectors(
    session: AsyncSession,
    node_ids: list[uuid.UUID],
) -> set[uuid.UUID]:
    """返回给定节点中已有 node_embedding 向量的 node_id 集合。

    检索出参用它标记 vector_ready：新建节点在后台补向量完成前会返回 False，
    避免调用方把「全文命中但无向量」误判为检索质量下降。
    """
    if not node_ids:
        return set()
    clauses = await _embedding_scope_clauses()
    stmt = (
        select(NodeEmbedding.node_id)
        .where(
            NodeEmbedding.node_id.in_(node_ids),
            NodeEmbedding.content_vector.isnot(None),
            *clauses,
        )
        .distinct()
    )
    result = await session.execute(stmt)
    return set(result.scalars().all())


async def find_requirements_by_refs(
    session: AsyncSession,
    refs: list[str],
) -> list[KnowledgeNode]:
    """批量按 requirement_key 或 properties.external_id 查 Requirement。"""
    if not refs:
        return []
    stmt = select(KnowledgeNode).where(
        KnowledgeNode.type == "Requirement",
        KnowledgeNode.status == "approved",
        KnowledgeNode.is_deleted == False,  # noqa: E712
        or_(
            KnowledgeNode.requirement_key.in_(refs),
            KnowledgeNode.properties["external_id"].astext.in_(refs),
        ),
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def find_requirements_by_ref(
    session: AsyncSession,
    ref: str,
) -> list[KnowledgeNode]:
    """按 requirement_key 或 properties.external_id 查 Requirement（approved/未删）。

    返回列表而非单值：external_id 未做唯一约束，跨 system 可能重名；
    调用方须在 len>1 时报歧义，提示改用 UUID。
    """
    stmt = select(KnowledgeNode).where(
        KnowledgeNode.type == "Requirement",
        KnowledgeNode.status == "approved",
        KnowledgeNode.is_deleted == False,  # noqa: E712
        or_(
            KnowledgeNode.requirement_key == ref,
            KnowledgeNode.properties["external_id"].astext == ref,
        ),
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_nodes_by_ids(
    session: AsyncSession,
    *,
    node_ids: list[uuid.UUID],
    status: str | None = "approved",
    include_deleted: bool = False,
    project_id: uuid.UUID | None = None,
) -> list[KnowledgeNode]:
    """按 id 列表批量查询节点（供审批异步嵌入/重嵌 worker 加载指定节点）。

    project_id 非空时强制按项目过滤（跨项目节点视为不存在）。
    不 commit。空列表直接返回空。
    """
    if not node_ids:
        return []
    stmt = select(KnowledgeNode).where(KnowledgeNode.id.in_(node_ids))
    if project_id is not None:
        stmt = stmt.where(KnowledgeNode.project_id == project_id)
    if status is not None:
        stmt = stmt.where(KnowledgeNode.status == status)
    if not include_deleted:
        stmt = stmt.where(KnowledgeNode.is_deleted == False)  # noqa: E712
    result = await session.execute(stmt)
    return list(result.scalars().all())


def merge_update_values(
    node: KnowledgeNode,
    *,
    properties: dict[str, Any] | None = None,
    tags: list[str] | None = None,
    tags_add: list[str] | None = None,
    tags_remove: list[str] | None = None,
    properties_patch: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, list[str] | None]:
    """把全量/增量更新参数合并为 (properties, tags)；None 表示不更新该字段。

    `properties`（整体替换）与 `properties_patch`（基于当前值合并）互斥。
    tags_add/tags_remove 以当前 tags 为基线做增删，幂等。
    """
    if properties is not None and properties_patch is not None:
        raise UserInputError("properties 与 properties_patch 互斥，请只提供一种")

    merged_properties: dict[str, Any] | None = None
    if properties_patch is not None:
        merged_properties = dict(node.properties or {})
        merged_properties.update(properties_patch)
    elif properties is not None:
        merged_properties = properties

    merged_tags: list[str] | None = None
    if tags is not None:
        merged_tags = list(tags)
    elif tags_add is not None or tags_remove is not None:
        merged_tags = list(node.tags or [])
        for tag in tags_add or []:
            if tag not in merged_tags:
                merged_tags.append(tag)
        remove = set(tags_remove or [])
        if remove:
            merged_tags = [tag for tag in merged_tags if tag not in remove]

    return merged_properties, merged_tags


async def regenerate_node_vectors_batch(
    session: AsyncSession,
    *,
    nodes: list[KnowledgeNode],
    embedding_client: EmbeddingClient,
) -> int:
    """批量重算节点 facet 向量（一次 embed，审批批量 update 用）。

    与 create 路径（后台入队补向量）不同：审批事务内直接写回，避免审批返回后
    出现向量窗口；50 个节点也只产生 1 次 embedding HTTP。不 commit。
    """
    if not nodes:
        return 0
    return await _write_facets_batch(
        session,
        node_meta=[
            (node.id, node.type, node.title, node.content, node.properties or {}) for node in nodes
        ],
        embedding_client=embedding_client,
    )


async def update_node(
    session: AsyncSession,
    *,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient | None,
    node_id: uuid.UUID,
    title: str | None = None,
    content: str | None = None,
    properties: dict[str, Any] | None = None,
    tags: list[str] | None = None,
    source: dict[str, Any] | None = None,
    tags_add: list[str] | None = None,
    tags_remove: list[str] | None = None,
    properties_patch: dict[str, Any] | None = None,
    expected_version: int | None = None,
    actor: str,
    regenerate_vector: bool = True,
    revision_action: str = "update",
    operation_id: str | None = None,
) -> KnowledgeNode:
    """更新节点字段并版本递增。

    规则：
    - 不允许修改 type 字段（节点类型不可变更），调用方需重新创建新节点
    - title/content/properties 任一更新且 regenerate_vector=True：重新生成 facet
      向量（facet 文本含属性段，属性变更同样影响向量）
    - properties 为整体替换；properties_patch 基于执行时节点值合并；tags_add/tags_remove
      以执行时 tags 为基线增删。两者互斥
    - 合并结果与当前值相同视为 no-op：不写 changes、不递增版本、不重算向量
    - 提供 expected_version 时做乐观并发校验，不一致抛 VersionConflictError
    - 版本号 +1
    - 审计日志记录变更前后关键字段

    不存在抛 NodeNotFoundError。不 commit。
    """
    node = await get_node(session, node_id, for_update=expected_version is not None)
    if expected_version is not None and node.version != expected_version:
        raise VersionConflictError(
            f"节点 {node_id} 版本冲突：期望 {expected_version}，当前 {node.version}，"
            "请重新读取后重试"
        )

    merged_properties, merged_tags = merge_update_values(
        node,
        properties=properties,
        tags=tags,
        tags_add=tags_add,
        tags_remove=tags_remove,
        properties_patch=properties_patch,
    )

    changes: dict[str, Any] = {}
    if title is not None and title != node.title:
        changes["title"] = {"from": node.title, "to": title}
        node.title = title
    if content is not None and content != node.content:
        changes["content"] = {"from": node.content[:200], "to": content[:200]}
        node.content = content
    if merged_properties is not None and merged_properties != node.properties:
        # 更新前重新校验必填字段（防止 properties 缺失关键字段）
        validate_node(node.type, merged_properties)
        changes["properties"] = "updated"
        node.properties = merged_properties
    if merged_tags is not None and merged_tags != node.tags:
        changes["tags"] = {"from": node.tags, "to": merged_tags}
        node.tags = merged_tags
    if source is not None:
        changes["source"] = "updated"
        node.source = source

    # 来源/属性变化时重算显式治理属性（人工验证标记保持不降级）。
    from reqradar.knowledge_svc.application.governance import compute_governance_profile

    profile = compute_governance_profile(
        node_type=node.type,
        source=dict(node.source or {}),
        quality=dict(node.quality or {}),
        properties=dict(node.properties or {}),
    )
    previous_governance = {
        "provenance_type": node.provenance_type,
        "trust_level": node.trust_level,
        "impact_level": node.impact_level,
    }
    if previous_governance != profile:
        changes["governance"] = {"from": previous_governance, "to": profile}

    if not changes:
        # 无变更直接返回，避免无谓的版本递增
        return node

    node.provenance_type = profile["provenance_type"]
    node.trust_level = profile["trust_level"]
    node.impact_level = profile["impact_level"]
    node.version += 1

    # 标题/正文/属性任一变更时重生成 facet 向量（embed 输入含属性段，属性变更影响向量）。
    if regenerate_vector and any(k in changes for k in ("title", "content", "properties")):
        if embedding_client is None:
            raise ValueError(
                "regenerate_vector=True 且 title/content/properties 变更时必须提供 embedding_client"
            )
        changes["vector_regenerated"] = True
        # 多向量 facet（32k 适配 D）
        await _store_facet_vectors(
            session,
            node_id=node.id,
            node_type=node.type,
            title=node.title,
            content=node.content,
            properties=node.properties,
            embedding_client=embedding_client,
        )

    # 标题变更时同步图投影的 title，避免 impact_analysis 等返回旧标题（同事务，不 commit）。
    # 节点不存在时 sync_node_title 静默无操作（图投影非真相源，一致性以 PG 为准）。
    if "title" in changes:
        await graph_store.sync_node_title(session, node.id, node.title)

    await session.flush()
    await record_revision(
        session,
        node,
        action=revision_action,
        actor=actor,
        operation_id=operation_id,
    )

    await write_audit_log(
        session,
        actor=actor,
        action="update",
        target_type="node",
        target_id=node.id,
        project_id=node.project_id,
        detail={
            "node_type": node.type,
            "version": node.version,
            "changes": changes,
        },
    )

    return node


async def add_edge(
    session: AsyncSession,
    *,
    graph_store: GraphStore,
    from_id: uuid.UUID,
    to_id: uuid.UUID,
    edge_type: str,
    properties: dict[str, Any] | None = None,
    actor: str,
) -> None:
    """创建图边（关系），仅写 AGE 图与审计日志。

    前置条件：from_id 与 to_id 对应的节点已存在（PG 表与 AGE 图均存在）。
    本方法不二次校验节点存在性（避免重复查询），由调用方保证。
    edge_type 经 schema.validate_edge_type 校验。

    不 commit。
    """
    validate_edge_type(edge_type)
    edge_props = dict(properties or {})
    # 注入审计元数据（边属性），与 PDD 4.3 边属性示例对齐；服务端强制覆盖防伪造
    edge_props["created_by"] = actor

    await graph_store.add_edge(
        session,
        from_id=from_id,
        to_id=to_id,
        edge_type=edge_type,
        properties=edge_props,
    )

    await write_audit_log(
        session,
        actor=actor,
        action="write",
        target_type="edge",
        detail={
            "edge_type": edge_type,
            "from_id": str(from_id),
            "to_id": str(to_id),
        },
    )


def _apply_status_filter(stmt: Select, status: str | None) -> Select:
    """status 过滤（list/count_nodes_by_project 共用口径，防两处漂移）。

    status=None 返回所有节点（含 archived），不过滤状态与软删除；
    status=approved 追加排除软删除。
    """
    if status is not None:
        stmt = stmt.where(KnowledgeNode.status == status)
        if status == "approved":
            stmt = stmt.where(KnowledgeNode.is_deleted == False)  # noqa: E712
    return stmt


async def list_nodes_by_project(
    session: AsyncSession,
    *,
    project_id: uuid.UUID | None,
    node_type: str | None = None,
    status: str | None = "approved",
    limit: int = 100,
    offset: int = 0,
    order_by: str | None = None,
) -> list[KnowledgeNode]:
    """按可选项目范围列出节点（支持类型与状态过滤、分页）。

    project_id=None 表示不添加项目过滤，供全库重嵌使用；项目节点与悬浮需求
    自然走同一查询。过滤规则：
    - status="approved"（默认）：仅返回 approved 且未软删除的节点
    - status="archived"：仅返回 archived 节点（is_deleted 隐含 True）
    - status=None：返回所有节点（含 archived），不过滤状态与软删除
    """
    stmt = _apply_status_filter(select(KnowledgeNode), status)
    if project_id is not None:
        stmt = stmt.where(KnowledgeNode.project_id == project_id)
    if node_type is not None:
        stmt = stmt.where(KnowledgeNode.type == node_type)

    if order_by == "id":
        # 按主键排序（唯一且稳定），用于 offset 分页遍历全量，避免非唯一排序键导致漏页/重页
        stmt = stmt.order_by(KnowledgeNode.id.asc())
    else:
        stmt = stmt.order_by(KnowledgeNode.created_at.desc())
    stmt = stmt.limit(limit).offset(offset)
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def list_requirements(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    module: str | None = None,
    source_doc_prefix: str | None = None,
    requirement_key: str | None = None,
    external_id: str | None = None,
    tags: tuple[str, ...] | None = None,
    tags_op: str = "all",
    order_by: str = "requirement_key",
    order: str = "asc",
    limit: int = 50,
    offset: int = 0,
    fields: tuple[str, ...] | None = None,
) -> tuple[list[KnowledgeNode], int]:
    """清单式枚举 Requirement（分页 + 属性过滤），返回 (rows, total)。

    消「清单类任务只能靠检索试探取并集」的无效调用：
    - project_id / system_id 双维度过滤（均不传由调用方做 Key scope 兜底；
      悬浮需求 project 为空，system 维度可枚举全系统需求）
    - module 精确 / source_doc 前缀（properties JSONB）——「列出 V2.15 批次
      全部需求」用 source_doc_prefix 一次圈定
    - tags 复用 FilterSpec 的 AND/OR 过滤语义
    - total 为命中总数（count 查询，非本页条数）
    - order_by：requirement_key（默认）/ created_at / updated_at；
      updated_at 取最后一条 audit_log action='update'，无更新回退 created_at
    排序默认 requirement_key 升序 NULLS LAST → created_at 升序；非主排序键
    追加 requirement_key/created_at/id 稳定 tie-breaker，避免跨页漏重。
    """
    if order_by not in {"requirement_key", "created_at", "updated_at"}:
        raise UserInputError(
            f"非法 order_by: {order_by!r}，可选: requirement_key/created_at/updated_at"
        )
    if order not in {"asc", "desc"}:
        raise UserInputError(f"非法 order: {order!r}，可选: asc/desc")
    clauses: list[ColumnElement[bool]] = [
        KnowledgeNode.type == "Requirement",
        KnowledgeNode.status == "approved",
        KnowledgeNode.is_deleted == False,  # noqa: E712
    ]
    if project_id is not None:
        clauses.append(KnowledgeNode.project_id == project_id)
    if module is not None:
        clauses.append(KnowledgeNode.properties["module"].astext == module)
    if source_doc_prefix is not None:
        clauses.append(KnowledgeNode.properties["source_doc"].astext.like(source_doc_prefix + "%"))
    if requirement_key is not None:
        # requirement_key 直查（已知唯一 ID 免翻分页）
        clauses.append(KnowledgeNode.requirement_key == requirement_key)
    if external_id is not None:
        # Jira/ADO 原始需求号（properties.external_id）
        clauses.append(KnowledgeNode.properties["external_id"].astext == external_id)
    if tags:
        # 复用 FilterSpec 的 tags AND/OR 编译（其自带 status/is_deleted 子句与
        # 上方 clauses 重复但语义一致，无害）
        clauses.extend(compile_sqlalchemy(FilterSpec(tags=tuple(tags), tags_op=tags_op)))

    total = (
        await session.execute(select(func.count()).select_from(KnowledgeNode).where(*clauses))
    ).scalar_one()

    primary_order: Any
    if order_by == "requirement_key":
        primary_order = (
            KnowledgeNode.requirement_key.desc().nullslast()
            if order == "desc"
            else KnowledgeNode.requirement_key.asc().nullslast()
        )
    elif order_by == "created_at":
        primary_order = (
            KnowledgeNode.created_at.desc() if order == "desc" else KnowledgeNode.created_at.asc()
        )
    else:
        last_update_at = (
            select(func.max(AuditLog.created_at))
            .where(
                AuditLog.target_type == "node",
                AuditLog.action == "update",
                AuditLog.target_id == KnowledgeNode.id,
            )
            .correlate(KnowledgeNode)
            .scalar_subquery()
        )
        updated_at = func.coalesce(last_update_at, KnowledgeNode.created_at)
        primary_order = updated_at.desc() if order == "desc" else updated_at.asc()

    tie_breakers: list[Any] = []
    if order_by != "requirement_key":
        tie_breakers.append(KnowledgeNode.requirement_key.asc().nullslast())
    if order_by != "created_at":
        tie_breakers.append(KnowledgeNode.created_at.asc())
    tie_breakers.append(KnowledgeNode.id.asc())

    # fields 仅作签名透传——SQL 层不做列投影
    # （scalars() 会把多列 Row 坍缩为首列），出参裁剪由工具层按 fields 过滤
    stmt = (
        select(KnowledgeNode)
        .where(*clauses)
        .order_by(primary_order, *tie_breakers)
        .limit(limit)
        .offset(offset)
    )
    rows = (await session.execute(stmt)).scalars().all()
    return list(rows), int(total)


async def count_nodes_by_project(
    session: AsyncSession,
    *,
    project_id: uuid.UUID | None,
    status: str | None = "approved",
) -> int:
    """统计可选项目范围内节点数（与 list_nodes_by_project 同过滤规则）。

    project_id=None 表示全库。供 reindex 后台任务预估总量、驱动进度展示。
    """
    stmt = _apply_status_filter(select(func.count()).select_from(KnowledgeNode), status)
    if project_id is not None:
        stmt = stmt.where(KnowledgeNode.project_id == project_id)
    result = await session.execute(stmt)
    return int(result.scalar() or 0)


async def batch_regenerate_vectors(
    session: AsyncSession,
    *,
    embedding_client: EmbeddingClient,
    nodes: list[KnowledgeNode],
    actor: str,
) -> int:
    """批量重新生成节点 facet 向量（不 commit，由调用方事务控制）。

    汇集所有节点所有 facet 文本，一次批量 embed（相比逐节点 embed_one 大幅减少
    HTTP 往返），供 reindex 后台任务使用。
    """
    if not nodes:
        return 0
    # 收敛到 _write_facets_batch 单一实现（批量 embed、幂等写回）。
    await _write_facets_batch(
        session,
        node_meta=[(n.id, n.type, n.title, n.content, n.properties) for n in nodes],
        embedding_client=embedding_client,
    )

    for node in nodes:
        await write_audit_log(
            session,
            actor=actor,
            action="update",
            target_type="node",
            target_id=node.id,
            project_id=node.project_id,
            detail={"vector_regenerated": True, "trigger": "reindex"},
        )
    await session.flush()
    return len(nodes)


async def batch_insert_requirements(
    session: AsyncSession,
    *,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient | None,
    nodes: list[KnowledgeNode],
    actor: str,
) -> dict[str, int]:
    """批量创建 Requirement 节点（创建路径，不 commit，由调用方事务控制）。

    ReqRadar 适配：requirement_key 由调用方（投影同步器）显式设置，不再使用
    system 域计数器分配。
    """
    if not nodes:
        return {"created": 0}

    session.add_all(nodes)
    await session.flush()  # 触发 server_default 生成 id 与 created_at

    # 写 facet 行：节点 id 需在 flush 后解析，故在 flush 之后汇总 node_meta 并收敛到
    # _write_facets_batch（与 create_node/update_node/batch_regenerate_vectors 复用）。
    if embedding_client:
        await _write_facets_batch(
            session,
            node_meta=[(n.id, n.type, n.title, n.content, n.properties) for n in nodes],
            embedding_client=embedding_client,
        )

    # AGE 图节点 + 审计日志
    for node in nodes:
        await graph_store.add_node(
            session,
            node_id=node.id,
            label=node.type,
            properties=_graph_props(node),
        )
        await write_audit_log(
            session,
            actor=actor,
            action="write",
            target_type="node",
            target_id=node.id,
            project_id=node.project_id,
            detail=await _node_write_audit_detail(session, node),
        )

    await session.flush()

    return {"created": len(nodes)}


async def get_distinct_tags(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    node_type: str | None = None,
) -> list[str]:
    """返回项目内所有节点的去重标签集合（用于标签语义扩展的词表）。

    仅统计未软删除节点（is_deleted=false）；tags 为 JSONB 数组，
    用 jsonb_array_elements_text 展开后 DISTINCT。node_type 非空时按类型过滤。
    """
    base = (
        "SELECT DISTINCT jsonb_array_elements_text(tags) AS tag "
        "FROM knowledge.knowledge_node "
        "WHERE project_id = :pid AND is_deleted = false AND tags IS NOT NULL"
    )
    if node_type is not None:
        base += " AND type = :nt"
    stmt = text(base)
    params: dict[str, Any] = {"pid": project_id}
    if node_type is not None:
        params["nt"] = node_type
    result = await session.execute(stmt, params)
    return [row[0] for row in result if row[0]]


async def list_project_profiles(
    session: AsyncSession,
    *,
    project_ids: list[uuid.UUID] | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[KnowledgeNode]:
    """列出 ProjectProfile 节点（用于 get_project_info 枚举可见项目）。

    仅返回未软删除且 approved 的画像节点。project_ids 非空时按项目 ID 过滤
    （用于 pm/dev 仅查 scope 内项目、或 get 单项目）。按 created_at 倒序，
    便于调用方按 project_id 去重时取最新。
    """
    stmt = (
        select(KnowledgeNode)
        .where(KnowledgeNode.type == "ProjectProfile")
        .where(*node_active_approved())
    )
    if project_ids is not None:
        stmt = stmt.where(KnowledgeNode.project_id.in_(project_ids))
    stmt = stmt.order_by(KnowledgeNode.created_at.desc()).limit(limit).offset(offset)
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def list_project_ids_with_profile(
    session: AsyncSession,
    *,
    project_ids: list[uuid.UUID],
) -> set[uuid.UUID]:
    """返回「已有 approved ProjectProfile 画像」的项目 ID 集合。

    与 list_project_profiles 的关键区别：按 project_id 去重（每个项目只算一次），
    不受「同一项目多份画像」影响。建档工具允许同项目存在多份画像，而
    list_project_profiles 的 LIMIT 是**全局**的（按 created_at 倒序取前 N 行），
    某项目画像过多时会把其他项目的画像挤出结果集——用后者做「是否已建档」的
    存在性判定会误判为「尚未建档」。
    """
    if not project_ids:
        return set()
    stmt = (
        select(KnowledgeNode.project_id)
        .where(KnowledgeNode.type == "ProjectProfile")
        .where(*node_active_approved())
        .where(KnowledgeNode.project_id.in_(project_ids))
        .distinct()
    )
    result = await session.execute(stmt)
    return {pid for pid in result.scalars().all() if pid is not None}


async def count_nodes_by_status(session: AsyncSession) -> dict[str, int]:
    """知识节点按状态计数（排除软删除；可视化总览用，只读）。"""
    result = await session.execute(
        select(KnowledgeNode.status, func.count())
        .where(KnowledgeNode.is_deleted == False)  # noqa: E712
        .group_by(KnowledgeNode.status)
    )
    return {status: int(cnt) for status, cnt in result.all()}


async def list_embedded_node_ids(
    session: AsyncSession, *, node_ids: list[uuid.UUID]
) -> set[uuid.UUID]:
    """批量返回已有 facet 向量记录的节点 id（可视化图页 vector_ready 标记用）。"""
    if not node_ids:
        return set()
    clauses = await _embedding_scope_clauses()
    result = await session.execute(
        select(NodeEmbedding.node_id)
        .where(
            NodeEmbedding.node_id.in_(node_ids),
            NodeEmbedding.content_vector.isnot(None),
            *clauses,
        )
        .distinct()
    )
    return {row[0] for row in result.all()}


async def list_graph_nodes(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    node_types: tuple[str, ...] | None = None,
    status: str | None = "approved",
    freshness: str | None = None,
    q: str | None = None,
    limit: int = 500,
    offset: int = 0,
) -> tuple[list[KnowledgeNode], int]:
    """图可视化节点页查询（知识图谱/列表视图数据源，只读）。

    - 复用 FilterSpec 编译（node_types/freshness 白名单校验随其 __post_init__ 抛错）
    - status 口径：approved（默认，已生效且未软删除）/ archived（已归档软删除节点）/
      all 或 None（全部状态含软删除）
    - q：title / requirement_key ILIKE 模糊匹配
    - created_at 倒序 + id 倒序（稳定序），limit/offset 分页遍历全量
    - 返回 (rows, total)：total 为命中总数（count 查询，前端算总页数）；不 commit
    """
    if status not in (None, "approved", "archived", "all"):
        raise UserInputError(f"非法 status: {status!r}，合法值: approved/archived/all/None")
    spec_status = "" if status is None or status == "all" else status
    spec = FilterSpec(
        project_id=project_id,
        node_types=node_types,
        status=spec_status,
        freshness=freshness,
        exclude_deleted=status == "approved",
    )
    clauses = compile_sqlalchemy(spec)
    if q:
        like = f"%{q}%"
        clauses.append(
            or_(
                KnowledgeNode.title.ilike(like),
                KnowledgeNode.requirement_key.ilike(like),
            )
        )
    total = int(
        (
            await session.execute(select(func.count()).select_from(KnowledgeNode).where(*clauses))
        ).scalar_one()
    )
    stmt = (
        select(KnowledgeNode)
        .where(*clauses)
        .order_by(KnowledgeNode.created_at.desc(), KnowledgeNode.id.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = list((await session.execute(stmt)).scalars().all())
    return rows, total


async def get_project_profiles_by_ids(
    session: AsyncSession, *, project_ids: list[uuid.UUID]
) -> list[KnowledgeNode]:
    """按业务 project_id 批量取项目档案节点（可视化列表视图项目标题桶）。

    语义注意：project_id 是业务外键（system_project 挂载/资产归属维度），
    非 ProjectProfile 节点主键；ProjectProfile.project_id 才是关联锚点。
    同一 project_id 理论上唯一对应一个档案节点，重复时由调用方取先到者。
    """
    if not project_ids:
        return []
    stmt = (
        select(KnowledgeNode)
        .where(
            KnowledgeNode.type == "ProjectProfile",
            KnowledgeNode.project_id.in_(project_ids),
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
        .order_by(KnowledgeNode.created_at.desc())
    )
    return list((await session.execute(stmt)).scalars().all())
