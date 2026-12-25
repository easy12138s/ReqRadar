"""审批 payload / 结构校验。

职责：提交批次时对 items 的结构（_validate_item_structure）与 payload 的
合规性（_validate_item_payload）做校验。校验失败抛 PayloadValidationError。

归属约束：ReqRadar 适配后所有节点必须归属 project（project_id 必填）。
节点/边类型校验复用 schema 层，保证单一实现。
"""

from typing import Any

from reqradar.knowledge_svc.knowledge.registry import canonical_node_type, get_node_def
from reqradar.knowledge_svc.knowledge.schema import (
    SchemaValidationError,
    validate_attribution,
    validate_edge_properties,
    validate_edge_type,
    validate_node,
    validate_node_type,
)


class PayloadValidationError(Exception):
    """payload 结构不合规时抛出。"""


def _validate_item_structure(item: dict[str, Any], idx: int) -> None:
    """校验 item 结构含必要字段。"""
    required_keys = {"item_type", "action", "entity_type", "payload"}
    missing = required_keys - set(item.keys())
    if missing:
        raise PayloadValidationError(
            f"item[{idx}] 缺失字段: {sorted(missing)}，必要字段: {sorted(required_keys)}"
        )

    if item["item_type"] not in ("node", "edge"):
        raise PayloadValidationError(
            f"item[{idx}] 非法 item_type: {item['item_type']}，合法值: node/edge"
        )

    if item["action"] not in ("create", "update", "delete"):
        raise PayloadValidationError(
            f"item[{idx}] 非法 action: {item['action']}，合法值: create/update/delete"
        )


def _validate_tag_fields(payload: dict[str, Any], idx: int) -> None:
    for key in ("tags", "tags_add", "tags_remove"):
        if key not in payload or payload[key] is None:
            continue
        value = payload[key]
        if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
            raise PayloadValidationError(f"item[{idx}] {key} 必须为字符串数组")


def _validate_item_payload(item: dict[str, Any], idx: int) -> None:
    """校验 payload 合规性（提交时校验，避免审批通过时才发现错误）。"""
    item_type = item["item_type"]
    action = item["action"]
    entity_type = item["entity_type"]
    payload = item["payload"]

    if not isinstance(payload, dict):
        raise PayloadValidationError(f"item[{idx}] payload 必须为 dict")

    # 执行器当前只实现 node+create / node+update / edge+create。
    # 未实现的 action 必须在提交时拒绝，避免“批次 approved 但什么都没发生”。
    if action == "delete":
        raise PayloadValidationError(
            f"item[{idx}] 暂不支持 delete action；如需软删除请另行实现并补充执行器"
        )
    if item_type == "edge" and action == "update":
        raise PayloadValidationError(f"item[{idx}] 暂不支持 edge+update；如需改边请删除后重建")

    if item_type == "node" and action == "create":
        # node + create：校验节点类型、必填字段与必填顶层字段。
        # 归属约束（所有类型 project_id 必填）统一走 schema.validate_attribution。
        required_top = ("title", "content", "created_by", "project_id")
        for required in required_top:
            if not payload.get(required):
                raise PayloadValidationError(
                    f"item[{idx}] node+create payload 缺必填字段: {required}"
                )
        try:
            validate_attribution(
                entity_type,
                project_id=payload.get("project_id"),
            )
        except SchemaValidationError as e:
            raise PayloadValidationError(f"item[{idx}] node+create 归属校验失败: {e}") from e
        properties = payload.get("properties")
        if not isinstance(properties, dict):
            raise PayloadValidationError(f"item[{idx}] node+create payload 缺 properties 或非 dict")
        try:
            validate_node(entity_type, properties)
        except SchemaValidationError as e:
            raise PayloadValidationError(f"item[{idx}] node+create 校验失败: {e}") from e
        _validate_tag_fields(payload, idx)

    elif item_type == "edge" and action == "create":
        # edge + create：校验边类型
        try:
            validate_edge_type(entity_type)
        except SchemaValidationError as e:
            raise PayloadValidationError(f"item[{idx}] edge+create 校验失败: {e}") from e

        # 校验 from_ref/to_ref 存在（支持批次内临时引用，PDD 5.3）
        has_from = "from_ref" in payload
        has_to = "to_ref" in payload
        if not has_from or not has_to:
            raise PayloadValidationError(f"item[{idx}] edge+create payload 缺 from_ref/to_ref")
        try:
            validate_edge_properties(payload.get("properties"))
        except SchemaValidationError as e:
            raise PayloadValidationError(f"item[{idx}] edge+create 属性校验失败: {e}") from e
        from_ref = str(payload.get("from_ref"))
        to_ref = str(payload.get("to_ref"))
        if from_ref == to_ref:
            raise PayloadValidationError(f"item[{idx}] edge+create 不允许自环: {from_ref}")
        try:
            import uuid as _uuid

            if _uuid.UUID(from_ref) == _uuid.UUID(to_ref):
                raise PayloadValidationError(f"item[{idx}] edge+create 不允许自环: {from_ref}")
        except ValueError:
            # 非 UUID 的批次内 ref：字符串相同已在上方拦截。
            pass

    elif item_type == "node" and action == "update":
        if not payload.get("node_id"):
            raise PayloadValidationError(f"item[{idx}] node+update payload 缺 node_id")
        change_keys = (
            "title",
            "content",
            "properties",
            "tags",
            "source",
            "tags_add",
            "tags_remove",
            "properties_patch",
        )
        has_change = any(payload.get(key) is not None for key in change_keys)
        if "project_id" in payload:
            raise PayloadValidationError(f"item[{idx}] node+update 不允许变更归属项目 project_id")
        if not has_change:
            raise PayloadValidationError(f"item[{idx}] node+update 至少提供一个变更字段")
        if "properties" in payload and "properties_patch" in payload:
            raise PayloadValidationError(f"item[{idx}] properties 与 properties_patch 互斥")
        base_version = payload.get("base_version")
        if base_version is not None and (not isinstance(base_version, int) or base_version < 1):
            raise PayloadValidationError(f"item[{idx}] base_version 必须为正整数")
        _validate_tag_fields(payload, idx)
        if "properties_patch" in payload and not isinstance(payload["properties_patch"], dict):
            raise PayloadValidationError(f"item[{idx}] properties_patch 必须为对象")
        # node + update 提交时做强校验：避免非法候选进入待审队列、直到审批写入时才失败。
        # properties 为全量替换（必须满足节点必填+字段白名单+枚举）；
        # properties_patch 为局部合并（校验字段白名单，完整校验在审批执行合并后由 update_node 完成）。
        try:
            validate_node_type(entity_type)
        except SchemaValidationError as e:
            raise PayloadValidationError(f"item[{idx}] node+update 校验失败: {e}") from e
        props = payload.get("properties")
        if props is not None:
            try:
                validate_node(entity_type, props)
            except SchemaValidationError as e:
                raise PayloadValidationError(f"item[{idx}] node+update 校验失败: {e}") from e
        patch = payload.get("properties_patch")
        if isinstance(patch, dict):
            canonical = canonical_node_type(entity_type)
            defn = get_node_def(canonical)
            allowed = set(defn.required_fields | defn.optional_fields)
            unknown = set(patch.keys()) - allowed
            if unknown:
                raise PayloadValidationError(
                    f"item[{idx}] node+update properties_patch 含未知字段: "
                    f"{sorted(unknown)}，合法字段: {sorted(allowed)}"
                )

    # node + update：提交时做强校验；edge+update / delete 已在函数入口拒绝。
