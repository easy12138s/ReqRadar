"""Message 类型 12 类与版本化 payload Schema 校验。"""

from __future__ import annotations

from typing import Any

from reqradar.cognitive_rt.domain.enums import MessageType

SUPPORTED_SCHEMA_VERSIONS = frozenset({"v1"})

# 每种消息类型 v1 必填字段（简洁、稳定契约）
PAYLOAD_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    MessageType.TEXT.value: (),
    MessageType.RUN_STATUS.value: ("status",),
    MessageType.TOOL_CALL.value: ("tool_name", "input"),
    MessageType.TOOL_RESULT.value: ("tool_name", "result"),
    MessageType.ARTIFACT_CREATED.value: ("artifact_id", "revision_id"),
    MessageType.ARTIFACT_DIFF.value: ("artifact_id", "from_revision_id", "to_revision_id"),
    MessageType.VALIDATION_RESULT.value: ("run_id", "run_result"),
    MessageType.KNOWLEDGE_SUGGESTION.value: ("title", "content"),
    MessageType.KNOWLEDGE_NOMINATION.value: ("title", "content"),
    MessageType.ACTION_REQUEST.value: ("action",),
    MessageType.USAGE_SUMMARY.value: ("usage",),
    MessageType.SESSION_STATUS.value: ("status",),
}


class MessageSchemaError(ValueError):
    code = "MESSAGE_SCHEMA_ERROR"


def validate_message_payload(
    message_type: str,
    payload: dict[str, Any] | None,
    *,
    schema_version: str = "v1",
) -> dict[str, Any]:
    if message_type not in {m.value for m in MessageType}:
        raise MessageSchemaError(f"未知消息类型: {message_type}")
    if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        raise MessageSchemaError(f"不支持的 payload schema 版本: {schema_version}")
    data = dict(payload or {})
    if schema_version == "v1":
        # 允许 payload 内显式携带 schema_version 且必须匹配
        if "schema_version" in data and str(data["schema_version"]) != schema_version:
            raise MessageSchemaError("payload.schema_version 不一致")
        missing = [
            field
            for field in PAYLOAD_REQUIRED_FIELDS.get(message_type, ())
            if data.get(field) in (None, "")
        ]
        if missing:
            raise MessageSchemaError(
                f"消息 {message_type} payload 缺少必需字段: {', '.join(missing)}"
            )
    return data
