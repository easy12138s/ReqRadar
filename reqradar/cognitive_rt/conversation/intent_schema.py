"""对话意图严格 JSON Schema 与解析（conversation_intent 第一步）。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from reqradar.cognitive_rt.domain.enums import Intent

ALLOWED_INTENTS = [i.value for i in Intent]
DEFAULT_CONFIDENCE_THRESHOLD = 0.7

INTENT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["intent", "params", "confidence"],
    "additionalProperties": False,
    "properties": {
        "intent": {"type": "string", "enum": ALLOWED_INTENTS},
        "params": {"type": "object"},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "reason": {"type": "string"},
    },
}


class IntentParseError(ValueError):
    code = "INTENT_SCHEMA_ERROR"


@dataclass
class IntentResult:
    intent: str
    params: dict[str, Any]
    confidence: float
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "params": dict(self.params),
            "confidence": self.confidence,
            "reason": self.reason,
        }


def parse_intent_response(raw: Any) -> IntentResult:
    """严格解析：必须为单个 JSON 对象，字段/类型/枚举/置信度全部校验。"""
    if isinstance(raw, dict):
        data = raw
    else:
        text = str(raw or "").strip()
        if not text:
            raise IntentParseError("意图输出为空")
        if text.startswith("```"):
            text = text.strip("`").strip()
            if text.lower().startswith("json"):
                text = text[4:].strip()
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise IntentParseError(f"意图输出不是合法 JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise IntentParseError("意图输出必须为 JSON 对象")
    allowed_keys = {"intent", "params", "confidence", "reason"}
    extra = set(data) - allowed_keys
    if extra:
        raise IntentParseError(f"意图输出包含非法字段: {sorted(extra)}")
    intent = data.get("intent")
    if intent not in ALLOWED_INTENTS:
        raise IntentParseError(f"未知 intent: {intent}")
    params = data.get("params")
    if not isinstance(params, dict):
        raise IntentParseError("params 必须为对象")
    confidence = data.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise IntentParseError("confidence 必须为数字")
    confidence = float(confidence)
    if not 0.0 <= confidence <= 1.0:
        raise IntentParseError("confidence 必须在 0~1")
    reason = data.get("reason") or ""
    if not isinstance(reason, str):
        raise IntentParseError("reason 必须为字符串")
    return IntentResult(intent=intent, params=params, confidence=confidence, reason=reason)
