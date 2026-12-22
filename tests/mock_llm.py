"""共享确定性 LLM 场景 — 单元测试客户端与 OpenAI 兼容 Mock 服务。

该模块只属于测试支持代码，不进入生产依赖：

- ``ScriptedLLMClient``：与 ``LiteLLMClient`` 接口相同，返回 Runner 需要的
  归一化结构，供单元/服务测试使用。
- ``create_mock_openai_app`` / ``app``：标准 OpenAI ``choices/message``
  HTTP 响应，供 E2E 容器内的 ``mock-llm`` 服务使用。

两条路径共用同一份场景数据，但分别验证不同边界；路由完全无状态，不按
全局请求计数推进剧本。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from typing import Any

from fastapi import FastAPI, Request

DEFAULT_REQUIREMENT_TEXT = "实现邮箱登录并限制连续失败次数"
AUTH_FILE_SENTINEL = "RR_AUTH_SENTINEL_7F3A9C"
# 与生产共享 embedding profile 默认维度一致（1024）；可通过环境变量显式隔离
EMBEDDING_DIMENSIONS = int(os.environ.get("EMBEDDING_DIMENSION", "1024"))

DIMENSION_IDS = [
    "understanding",
    "impact",
    "risk",
    "change",
    "decision",
    "evidence",
    "verification",
]

STEP_1_TOOL_CALL = {
    "id": "call_read_auth_file",
    "name": "read_file",
    "arguments": json.dumps({"path": "auth.py"}, ensure_ascii=False),
}

STEP_2_STEP_DATA: dict[str, Any] = {
    "reasoning": "已读取 auth.py，确认邮箱登录入口与失败计数位置，继续评估风险和变更范围。",
    "dimension_status": {
        "understanding": "sufficient",
        "impact": "in_progress",
        "risk": "in_progress",
        "change": "in_progress",
        "decision": "insufficient",
        "evidence": "in_progress",
        "verification": "insufficient",
    },
    "key_findings": [
        {
            "dimension": "impact",
            "finding": "auth.py 中的 login 流程需要加入邮箱登录校验与连续失败次数限制",
            "confidence": "high",
        }
    ],
    "next_actions": [
        {
            "priority": 1,
            "action": "评估失败锁定对现有会话和权限逻辑的影响",
            "reason": "登录失败计数会影响认证主流程",
            "suggested_tools": ["read_file"],
        }
    ],
    "final_step": False,
}

STEP_3_STEP_DATA: dict[str, Any] = {
    "reasoning": "邮箱登录、失败锁定、影响范围与验证要点均已形成结论，所有维度达到 sufficient。",
    "dimension_status": {dimension: "sufficient" for dimension in DIMENSION_IDS},
    "key_findings": [
        {
            "dimension": "verification",
            "finding": "验证连续失败 5 次后邮箱登录被锁定，并确认解锁时间窗口",
            "confidence": "high",
        }
    ],
    "next_actions": [],
    "final_step": True,
}

EXPECTED_REPORT_DATA: dict[str, Any] = {
    "requirement_title": "邮箱登录需求分析",
    "requirement_understanding": "在现有认证模块中实现邮箱登录，并对连续失败次数进行限制。",
    "executive_summary": "邮箱登录需求分析结论：在 auth.py 中扩展邮箱登录入口，并增加失败次数锁定策略。",
    "technical_summary": "认证流程复用现有 login 函数，新增邮箱格式校验与失败计数器。",
    "impact_narrative": "主要影响 auth.py 的登录流程与会话创建逻辑。",
    "risk_narrative": "失败计数若未持久化，重启后可能绕过锁定策略。",
    "risk_level": "medium",
    "decision_highlights": [
        "在 auth.py 中新增邮箱登录入口",
        "连续失败达到阈值后锁定账户 30 分钟",
    ],
    "impact_domains": [
        {
            "domain": "认证",
            "confidence": "high",
            "basis": "auth.py 中的登录实现",
            "inferred": False,
        }
    ],
    "impact_modules": [{"path": "auth.py", "symbols": ["login", "lock_account"]}],
    "change_assessment": [
        {
            "module": "auth.py",
            "change_type": "modify",
            "impact_level": "medium",
            "reason": "扩展邮箱登录并加入失败计数",
        }
    ],
    "risks": [
        {
            "description": "失败计数未持久化导致锁定失效",
            "severity": "medium",
            "scope": "auth.py",
            "mitigation": "将计数写入共享存储并设置过期时间",
        }
    ],
    "decision_summary": {
        "summary": "邮箱登录需求可行，按认证模块内聚实现。",
        "decisions": [
            {
                "topic": "邮箱登录",
                "decision": "复用现有登录流程扩展邮箱认证",
                "rationale": "auth.py 已具备认证入口",
                "implications": ["需补充邮箱格式校验", "需记录失败次数"],
            }
        ],
        "open_questions": [],
        "follow_ups": ["补充失败锁定集成测试"],
    },
    "evidence_items": [
        {
            "kind": "code_evidence",
            "source": "auth.py",
            "summary": "auth.py 实现登录流程并包含失败计数逻辑",
            "confidence": "high",
        }
    ],
    "verification_points": [
        "邮箱登录成功后创建会话",
        "连续失败 5 次后锁定账户 30 分钟",
        "锁定时间结束后可再次尝试登录",
    ],
    "implementation_suggestion": "在 auth.py 中集中实现邮箱校验与失败计数，避免分散到多个模块。",
    "priority": "medium",
    "priority_reason": "影响认证主流程，但改动范围可控。",
    "terms": [{"term": "邮箱登录", "definition": "使用邮箱作为登录标识", "domain": "认证"}],
    "keywords": ["邮箱登录", "失败锁定", "auth.py"],
    "constraints": ["连续失败次数需要持久化"],
    "structured_constraints": [],
    "contributors": [],
    "warnings": [],
}


def _last_user_content(messages: list[dict[str, Any]]) -> str:
    """返回最后一条 user 消息的文本内容。"""
    for message in reversed(messages):
        if message.get("role") == "user":
            content = message.get("content", "")
            return content if isinstance(content, str) else str(content)
    return ""


def _detect_step(messages: list[dict[str, Any]]) -> int | None:
    """从最后一条 user prompt 中识别“步骤 N/...”形式的推理步数。"""
    match = re.search(r"步骤\s*(\d+)\s*/", _last_user_content(messages))
    return int(match.group(1)) if match else None


def _tool_call_arguments(tool_calls: list[dict[str, Any]]) -> list[dict[str, str]]:
    """将标准 OpenAI tool_calls 归一化为 Runner 需要的结构。"""
    normalized: list[dict[str, str]] = []
    for index, tool_call in enumerate(tool_calls):
        function = tool_call.get("function", {})
        normalized.append(
            {
                "id": tool_call.get("id") or f"call_{index}",
                "name": function.get("name", ""),
                "arguments": function.get("arguments", "{}"),
            }
        )
    return normalized


def _assistant_message(
    content: str | None,
    tool_calls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """构造 OpenAI assistant 消息。"""
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return message


def _openai_tool_call(call_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """构造标准 OpenAI tool_call。"""
    return {
        "id": call_id,
        "type": "function",
        "function": {
            "name": name,
            "arguments": json.dumps(arguments, ensure_ascii=False),
        },
    }


def _step_payload(step: int | None) -> dict[str, Any] | None:
    """按步骤返回结构化分析结果。"""
    if step == 2:
        return STEP_2_STEP_DATA
    if step == 3:
        return STEP_3_STEP_DATA
    return None


def _chat_completion(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
) -> tuple[str | None, list[dict[str, Any]], str]:
    """无状态路由：返回 (content, tool_calls, finish_reason)。"""
    step = _detect_step(messages)

    if tools:
        if step == 1:
            tool_calls = [
                _openai_tool_call(
                    STEP_1_TOOL_CALL["id"],
                    STEP_1_TOOL_CALL["name"],
                    json.loads(STEP_1_TOOL_CALL["arguments"]),
                )
            ]
            return None, tool_calls, "tool_calls"

        payload = _step_payload(step)
        if payload is not None:
            return json.dumps(payload, ensure_ascii=False), [], "stop"

        # 工具能力探测或其他简单请求：返回不触发工具的普通响应
        return "ok", [], "stop"

    # 报告阶段：无 tools，返回固定结构化报告
    return json.dumps(EXPECTED_REPORT_DATA, ensure_ascii=False), [], "stop"


def _embedding_vector(text: str, index: int) -> list[float]:
    """根据输入文本和索引生成确定性归一化向量（默认 1024 维）。"""
    digest = hashlib.sha256(f"{index}:{text}".encode()).digest()
    raw = [digest[i % len(digest)] / 127.5 - 1.0 for i in range(EMBEDDING_DIMENSIONS)]
    norm = math.sqrt(sum(v * v for v in raw)) or 1.0
    return [round(v / norm, 6) for v in raw]


class ScriptedLLMClient:
    """与 LiteLLMClient 接口一致的确定性测试客户端。"""

    def __init__(self) -> None:
        self._api_key = "test"
        self.calls: list[dict[str, Any]] = []

    async def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> str | None:
        """纯文本补全：报告阶段返回固定报告 JSON。"""
        self.calls.append({"kind": "complete", "messages": messages})
        return json.dumps(EXPECTED_REPORT_DATA, ensure_ascii=False)

    async def complete_structured(
        self,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        **kwargs: Any,
    ) -> dict | None:
        """结构化输出：报告 schema 返回固定报告，其余返回步骤数据。"""
        self.calls.append({"kind": "complete_structured", "schema": schema})
        if "requirement_title" in json.dumps(schema, ensure_ascii=False):
            return json.loads(json.dumps(EXPECTED_REPORT_DATA, ensure_ascii=False))
        payload = _step_payload(_detect_step(messages))
        return json.loads(json.dumps(payload, ensure_ascii=False)) if payload else None

    async def complete_with_tools(
        self,
        messages: list[dict[str, str]],
        tools: list[dict[str, Any]],
        **kwargs: Any,
    ) -> dict[str, Any]:
        """工具调用补全：返回 LiteLLMClient 归一化后的结构。"""
        content, tool_calls, finish_reason = _chat_completion(messages, tools)
        self.calls.append(
            {
                "kind": "complete_with_tools",
                "step": _detect_step(messages),
                "tools": [tool.get("function", {}).get("name", "") for tool in tools],
                "finish_reason": finish_reason,
            }
        )
        return {
            "content": content,
            "tool_calls": _tool_call_arguments(tool_calls),
            "assistant_message": _assistant_message(content, tool_calls),
            "tokens": 100,
        }

    async def supports_tool_calling(self) -> bool:
        """测试客户端始终声明支持工具调用。"""
        return True

    def estimate_tokens(self, messages: list[dict[str, str]] | list[dict[str, Any]]) -> int:
        """粗略估算 token 数。"""
        return len(str(messages)) // 4

    async def close(self) -> None:
        """关闭客户端（无状态，无需清理）。"""
        return None


def create_mock_openai_app() -> FastAPI:
    """创建 OpenAI 兼容 Mock 服务，供 E2E 容器使用。"""
    mock_app = FastAPI(title="ReqRadar Mock LLM", version="1.0.0")
    calls: list[dict[str, Any]] = []

    @mock_app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "mock-llm"}

    @mock_app.get("/__mock__/calls")
    async def get_calls() -> dict[str, Any]:
        return {"calls": list(calls), "total": len(calls)}

    @mock_app.post("/__mock__/reset")
    async def reset_calls() -> dict[str, Any]:
        calls.clear()
        return {"status": "ok", "total": 0}

    @mock_app.post("/v1/chat/completions")
    async def chat_completions(request: Request) -> dict[str, Any]:
        body = await request.json()
        messages = body.get("messages", [])
        tools = body.get("tools") or []
        step = _detect_step(messages)
        content, tool_calls, finish_reason = _chat_completion(messages, tools)
        calls.append(
            {
                "kind": "chat.completion",
                "step": step,
                "tools": [tool.get("function", {}).get("name", "") for tool in tools],
                "finish_reason": finish_reason,
                "prompt_preview": _last_user_content(messages)[:200],
            }
        )
        usage = {
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
        }
        message = _assistant_message(content, tool_calls)
        return {
            "id": "chatcmpl-mock",
            "object": "chat.completion",
            "created": 0,
            "model": body.get("model", "mock-model"),
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": finish_reason,
                }
            ],
            "usage": usage,
        }

    @mock_app.post("/embed")
    async def embed_contract(request: Request) -> dict[str, Any]:
        """共享 embedding 服务 `/embed` 契约（ingestion/index 统一走此端点）。"""
        body = await request.json()
        texts = list(body.get("texts") or [])
        calls.append(
            {
                "kind": "embed",
                "input_count": len(texts),
                "prompt_preview": str(texts[0])[:200] if texts else "",
            }
        )
        return {
            "embeddings": [
                _embedding_vector(text, index) for index, text in enumerate(texts)
            ],
            "dimension": EMBEDDING_DIMENSIONS,
        }

    @mock_app.post("/v1/embeddings")
    async def embeddings(request: Request) -> dict[str, Any]:
        body = await request.json()
        raw_input = body.get("input", [])
        inputs = [raw_input] if isinstance(raw_input, str) else list(raw_input)
        data = [
            {
                "object": "embedding",
                "index": index,
                "embedding": _embedding_vector(text, index),
            }
            for index, text in enumerate(inputs)
        ]
        calls.append(
            {
                "kind": "embeddings",
                "input_count": len(inputs),
                "prompt_preview": str(inputs[0])[:200] if inputs else "",
            }
        )
        return {
            "object": "list",
            "data": data,
            "model": body.get("model", "mock-embedding"),
            "usage": {"prompt_tokens": len(inputs), "total_tokens": len(inputs)},
        }

    return mock_app


app = create_mock_openai_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
