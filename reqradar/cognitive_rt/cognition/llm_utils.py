from __future__ import annotations

"""Agent 层 - LLM 调用工具函数"""

import json
import logging
import re

logger = logging.getLogger("reqradar.cognitive_rt.cognition.llm_utils")


def _strip_thinking_tags(text: str) -> str:
    """Remove MiniMax-style ◀thinking▶ and ◀reasoning_content▶ tags."""
    text = re.sub(r"◀thinking▶.*?◀/thinking▶", "", text, flags=re.DOTALL)
    text = re.sub(r"◀reasoning_content▶.*?◀/reasoning_content▶", "", text, flags=re.DOTALL)
    return text.strip()


def _parse_json_response(response: str):
    """从 LLM 响应中提取 JSON，兼容 markdown 代码块包裹、JSON 数组和前后说明文字。"""
    text = _strip_thinking_tags(response)
    if not text:
        raise ValueError("empty response")

    # 剥离 markdown 代码块围栏（```json ... ``` 或 ``` ... ```）
    fence = re.search(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL)
    if fence:
        text = fence.group(1).strip()

    # 先尝试整段解析
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        pass

    # 再尝试从每个 { / [ 起始位置做 raw_decode，兼容“JSON + 说明文字”的混合输出
    decoder = json.JSONDecoder()
    for opener in ("{", "["):
        for idx, ch in enumerate(text):
            if ch != opener:
                continue
            try:
                obj, _ = decoder.raw_decode(text[idx:])
                return obj
            except (json.JSONDecodeError, ValueError):
                continue

    # 都失败时抛出原始的解析异常，交由调用方记录
    return json.loads(text)


async def _call_llm_structured(
    llm_client, messages: list[dict], schema: dict, **kwargs
) -> dict | None:
    """调用 LLM 获取结构化输出。function calling 优先，失败时 fallback 到 complete + 文本解析。"""
    structured = await llm_client.complete_structured(messages, schema, **kwargs)
    if structured is not None:
        logger.debug("LLM function calling succeeded for %s", schema.get("name", "unknown"))
        return structured

    # Fallback: complete + parse JSON from response text
    logger.info(
        "Function calling returned None for %s, falling back to complete + text parsing",
        schema.get("name", "unknown"),
    )
    response = await llm_client.complete(messages, **kwargs)
    if response:
        cleaned = _strip_thinking_tags(response)
        try:
            return _parse_json_response(cleaned)
        except (json.JSONDecodeError, ValueError) as e:
            logger.warning(
                "Fallback text parsing also failed for %s: %s", schema.get("name", "unknown"), e
            )
    return None


async def _complete_with_tools(
    llm_client, messages: list[dict], tools: list[dict], **kwargs
) -> dict | None:
    """调用LLM的tool_use接口，失败时返回None"""
    try:
        result = await llm_client.complete_with_tools(messages, tools, **kwargs)
        if result is not None:
            if "tool_calls" in result:
                logger.debug(
                    "complete_with_tools returned %d tool calls",
                    len(result["tool_calls"]),
                )
            elif "content" in result:
                logger.debug(
                    "complete_with_tools returned content (%d chars)", len(result["content"])
                )
        return result
    except Exception as e:
        logger.warning("complete_with_tools error: %s", e)
        return None
