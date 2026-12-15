"""长对话历史截断的原子性单元测试（P0-3）。

覆盖 _safe_truncate_history：
- 超过 max_tokens 时按组截断；
- assistant(tool_calls) 与其全部 tool 结果一起保留/丢弃；
- 不产生孤儿 tool 消息，也不产生缺结果的 tool_calls；
- tool_call_id 顺序与 assistant.tool_calls 一致。
"""

from __future__ import annotations

from reqradar.cognitive_rt.cognition.runner import _safe_truncate_history


class FakeLLMClient:
    """与 LiteLLMClient.estimate_tokens 一致的简单估算器（len(str)//4）。"""

    def estimate_tokens(self, messages: list[dict]) -> int:
        return len(str(messages)) // 4


def _tool_call(call_id: str, name: str = "read_file") -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": '{"path":"x"}'},
    }


def _build_long_history(steps: int = 12, tool_calls_per_step: int = 2) -> list[dict]:
    """构造长历史：每步 user -> assistant(tool_calls) -> 多个 tool -> assistant 总结。"""
    history: list[dict] = []
    for step in range(steps):
        history.append({"role": "user", "content": f"step {step} user prompt " + "x" * 300})
        calls = [
            _tool_call(f"call-{step}-{k}", name=f"tool_{k}")
            for k in range(tool_calls_per_step)
        ]
        history.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": calls,
            }
        )
        for k in range(tool_calls_per_step):
            # 故意让结果顺序与 tool_calls 相反，验证输出仍按 tool_call_id 顺序排列
            idx = tool_calls_per_step - 1 - k
            history.append(
                {
                    "role": "tool",
                    "tool_call_id": f"call-{step}-{idx}",
                    "content": f"result step={step} tool={idx} " + "y" * 700,
                }
            )
        history.append(
            {
                "role": "assistant",
                "content": f"step {step} summary " + "z" * 200,
            }
        )
    return history


def _assert_pairs_valid(history: list[dict]) -> None:
    """断言所有 tool_calls 与 tool 结果严格配对且顺序一致。"""
    i = 0
    while i < len(history):
        msg = history[i]
        if msg.get("role") == "tool":
            raise AssertionError(f"出现孤儿 tool 消息: {msg.get('tool_call_id')}")
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            expected_ids = [tc["id"] for tc in msg["tool_calls"]]
            actual_ids: list[str] = []
            j = i + 1
            while j < len(history) and history[j].get("role") == "tool":
                actual_ids.append(history[j].get("tool_call_id"))
                j += 1
            assert actual_ids == expected_ids, (
                f"tool_call_id 顺序/完整性不匹配: expected={expected_ids} actual={actual_ids}"
            )
            i = j
            continue
        i += 1


class TestSafeTruncateHistory:
    def test_long_history_truncates_atomically(self) -> None:
        history = _build_long_history(steps=12, tool_calls_per_step=2)
        client = FakeLLMClient()
        assert client.estimate_tokens(history) > 6000

        truncated = _safe_truncate_history(history, client, max_tokens=6000)

        assert truncated, "至少应保留最新的一组对话"
        assert client.estimate_tokens(truncated) <= 6000
        assert len(truncated) < len(history)
        _assert_pairs_valid(truncated)
        # 最新消息必须保留
        assert truncated[-1] == history[-1]

    def test_truncation_never_leaves_orphan_or_missing_tool_results(self) -> None:
        history = _build_long_history(steps=8, tool_calls_per_step=3)
        client = FakeLLMClient()

        # 逐步收紧预算，覆盖各种把边界切在 assistant/tool 中间的情况
        for max_tokens in range(500, 4500, 137):
            truncated = _safe_truncate_history(history, client, max_tokens=max_tokens)
            _assert_pairs_valid(truncated)
            if truncated:
                assert client.estimate_tokens(truncated) <= max_tokens

    def test_incomplete_tool_calls_group_is_dropped(self) -> None:
        history = [
            {"role": "user", "content": "a" * 800},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [_tool_call("call-a"), _tool_call("call-b")],
            },
            {"role": "tool", "tool_call_id": "call-a", "content": "result a"},
            # 缺少 call-b 的结果
            {"role": "user", "content": "next " + "b" * 800},
        ]
        client = FakeLLMClient()
        truncated = _safe_truncate_history(history, client, max_tokens=120)
        _assert_pairs_valid(truncated)
        assert all(m.get("role") != "tool" for m in truncated)
        assert not any(
            m.get("role") == "assistant" and m.get("tool_calls") for m in truncated
        )

    def test_orphan_tool_message_dropped(self) -> None:
        history = [
            {"role": "tool", "tool_call_id": "orphan", "content": "orphan result"},
            {"role": "user", "content": "keep me " + "c" * 400},
        ]
        client = FakeLLMClient()
        truncated = _safe_truncate_history(history, client, max_tokens=10_000)
        # 未超预算时原样返回（调用方保证历史本身合法）；超预算从组截断时孤儿被丢弃
        assert truncated == history
        forced = _safe_truncate_history(history, client, max_tokens=1)
        assert all(m.get("role") != "tool" for m in forced)
