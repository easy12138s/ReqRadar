#!/usr/bin/env python3
"""Agent 认知使用评测脚本（Project Cognition V2 T4.4）。

对固定样例项目通过 MCP JSON-RPC 执行三类任务：
1) 定位模块（get_module_context）
2) 解释规则（get_project_cognition + search_knowledge）
3) 评估需求影响（get_task_context + analyze_impact_scope）

记录工具调用次数、响应字符/token 估算、错误数与人工评分字段，输出 Markdown 报告模板。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass
class TaskResult:
    name: str
    description: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    response_chars: int = 0
    error_count: int = 0
    returned_items: int = 0
    human_readability_score: int | None = None
    human_accuracy_score: int | None = None
    notes: str = ""

    @property
    def call_count(self) -> int:
        return len(self.tool_calls)

    @property
    def approx_tokens(self) -> int:
        return max(1, self.response_chars // 4)


def _parse_sse_json(text: str) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            parsed = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            messages.append(parsed)
    return messages


def _extract_tool_result(rpc_payload: dict[str, Any]) -> Any:
    result = rpc_payload.get("result") if isinstance(rpc_payload, dict) else None
    if not isinstance(result, dict):
        return result
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"]
    content = result.get("content")
    if isinstance(content, list):
        texts: list[str] = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                texts.append(item["text"])
        joined = "\n".join(texts).strip()
        if joined:
            try:
                return json.loads(joined)
            except json.JSONDecodeError:
                return {"text": joined}
    return result


def _count_items(value: Any) -> int:
    if isinstance(value, list):
        return len(value)
    if isinstance(value, dict):
        total = 0
        for key in (
            "modules",
            "requirements",
            "rules",
            "code_snippets",
            "dimensions",
            "key_items",
            "code_modules",
            "related_knowledge",
            "attention",
            "fused",
            "items",
        ):
            if isinstance(value.get(key), list):
                total += len(value[key])
        return total
    return 0


class MCPJsonRpcClient:
    """最小 MCP streamable HTTP JSON-RPC 客户端（仅用于评测脚本）。"""

    def __init__(self, url: str, api_key: str, *, timeout: float = 60.0) -> None:
        self._url = url
        self._api_key = api_key
        self._timeout = timeout
        self._client: httpx.AsyncClient | None = None
        self._rpc_id = 0
        self._session_id: str | None = None

    async def __aenter__(self) -> MCPJsonRpcClient:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        self._client = httpx.AsyncClient(timeout=self._timeout, headers=headers)
        await self._initialize()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _next_id(self) -> int:
        self._rpc_id += 1
        return self._rpc_id

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    async def _post(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        assert self._client is not None
        resp = await self._client.post(self._url, json=payload, headers=self._headers())
        resp.raise_for_status()
        session_id = resp.headers.get("mcp-session-id")
        if session_id:
            self._session_id = session_id
        if not resp.text.strip():
            return None
        content_type = resp.headers.get("content-type", "")
        if "text/event-stream" in content_type or resp.text.lstrip().startswith("data:"):
            messages = _parse_sse_json(resp.text)
            for message in messages:
                if message.get("id") == payload.get("id"):
                    return message
            return messages[-1] if messages else None
        try:
            parsed = resp.json()
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    async def _initialize(self) -> None:
        response = await self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "reqradar-eval-agent-cognition", "version": "1.0"},
                },
            }
        )
        if response and "error" in response:
            raise RuntimeError(f"MCP initialize 失败: {response['error']}")
        try:
            await self._post(
                {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
            )
        except Exception:  # noqa: BLE001 - 部分服务端不需要该通知
            pass

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        response = await self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )
        if response is None:
            raise RuntimeError(f"MCP 工具调用无响应: {name}")
        if "error" in response:
            raise RuntimeError(f"MCP 工具调用失败 {name}: {response['error']}")
        return _extract_tool_result(response)


async def _run_task(
    client: MCPJsonRpcClient,
    task: TaskResult,
    calls: list[tuple[str, dict[str, Any]]],
) -> None:
    for tool_name, arguments in calls:
        try:
            result = await client.call_tool(tool_name, arguments)
            chars = len(json.dumps(result, ensure_ascii=False, default=str))
            task.tool_calls.append(
                {
                    "tool": tool_name,
                    "arguments": arguments,
                    "response_chars": chars,
                    "error": None,
                }
            )
            task.response_chars += chars
            task.returned_items += _count_items(result)
        except Exception as exc:  # noqa: BLE001
            task.error_count += 1
            task.tool_calls.append(
                {
                    "tool": tool_name,
                    "arguments": arguments,
                    "response_chars": 0,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )


def build_tasks(
    *,
    project_id: str | None,
    module: str,
    file_path: str,
    requirement_id: str | None,
    task_text: str,
    budget_tokens: int,
) -> list[tuple[TaskResult, list[tuple[str, dict[str, Any]]]]]:
    project_arg = {"project_id": project_id} if project_id else {}
    locate = TaskResult(
        name="locate_module",
        description=f"定位业务模块 {module} 的职责、边界、关联需求与代码位置",
    )
    locate_calls = [
        ("get_module_context", {"module": module, **project_arg}),
    ]
    explain = TaskResult(
        name="explain_rules",
        description="解释与任务相关的业务规则/约束，不重复全量扫描代码",
    )
    explain_calls = [
        (
            "get_project_cognition",
            {"level": "overview", "dimension": "governance", **project_arg},
        ),
        (
            "search_knowledge",
            {
                "query": task_text,
                "preset": "project_context",
                "node_types": ["Constraint", "Decision"],
                "top_k": 5,
                **project_arg,
            },
        ),
    ]
    impact = TaskResult(
        name="assess_requirement_impact",
        description="评估需求对模块/代码/约束的影响面",
    )
    impact_calls: list[tuple[str, dict[str, Any]]] = [
        (
            "get_task_context",
            {
                "task": task_text,
                "modules": [module],
                "files": [file_path],
                "budget_tokens": budget_tokens,
                **project_arg,
            },
        )
    ]
    if requirement_id:
        impact_calls.append(
            (
                "analyze_impact_scope",
                {
                    "requirement_id": requirement_id,
                    "module": module,
                    **project_arg,
                },
            )
        )
    return [(locate, locate_calls), (explain, explain_calls), (impact, impact_calls)]


def render_report(
    results: list[TaskResult],
    *,
    project_id: str | None,
    generated_at: str,
) -> str:
    lines: list[str] = [
        "# ReqRadar Agent 认知使用评测报告",
        "",
        f"- 项目：`{project_id or 'MCP Key 绑定项目'}`",
        f"- 生成时间：{generated_at}",
        "- 验收口径：无需重复全量扫描代码即可回答模块职责/规则/影响面；错误判断数下降；人工可读性评分。",
        "",
        "## 汇总",
        "",
        "| 任务 | 工具调用次数 | 响应字符 | 估算 tokens | 返回条目 | 错误数 | 人工正确性(1-5) | 人工可读性(1-5) | 备注 |",
        "|---|---:|---:|---:|---:|---:|---|---|---|",
    ]
    total_calls = 0
    total_errors = 0
    for task in results:
        total_calls += task.call_count
        total_errors += task.error_count
        lines.append(
            "| {name} | {calls} | {chars} | {tokens} | {items} | {errors} | {acc} | {read} | {notes} |".format(
                name=task.name,
                calls=task.call_count,
                chars=task.response_chars,
                tokens=task.approx_tokens,
                items=task.returned_items,
                errors=task.error_count,
                acc="" if task.human_accuracy_score is None else task.human_accuracy_score,
                read="" if task.human_readability_score is None else task.human_readability_score,
                notes=task.notes,
            )
        )
    lines.extend(
        [
            "",
            f"- 总工具调用：{total_calls}",
            f"- 总错误数：{total_errors}",
            f"- 自动判定：{'通过' if total_errors == 0 and total_calls > 0 else '需人工复核'}",
            "",
            "## 任务明细",
            "",
        ]
    )
    for task in results:
        lines.append(f"### {task.name}")
        lines.append("")
        lines.append(task.description)
        lines.append("")
        for call in task.tool_calls:
            lines.append(
                f"- `{call['tool']}` args=`{json.dumps(call['arguments'], ensure_ascii=False)}`"
                f" chars={call['response_chars']}"
                + (f" error={call['error']}" if call.get("error") else "")
            )
        lines.append("")
    lines.append("> 人工评分字段由评审人回填（1-5 分），用于跟踪认知接口可用性改进。")
    lines.append("")
    return "\n".join(lines)


async def _run_eval(args: argparse.Namespace) -> list[TaskResult]:
    tasks = build_tasks(
        project_id=args.project_id,
        module=args.module,
        file_path=args.file,
        requirement_id=args.requirement,
        task_text=args.task,
        budget_tokens=args.budget_tokens,
    )
    async with MCPJsonRpcClient(args.mcp_url, args.api_key) as client:
        for task, calls in tasks:
            await _run_task(client, task, calls)
    return [task for task, _ in tasks]


def main(argv: list[str] | None = None) -> int:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    parser = argparse.ArgumentParser(description="ReqRadar Agent 认知使用评测")
    parser.add_argument(
        "--mcp-url",
        default=os.environ.get("MCP_URL", "http://127.0.0.1:29000/mcp"),
    )
    parser.add_argument("--api-key", default=os.environ.get("MCP_API_KEY", ""))
    parser.add_argument("--project-id", default=None)
    parser.add_argument("--module", default="auth")
    parser.add_argument("--file", default="auth.py")
    parser.add_argument("--requirement", default=None)
    parser.add_argument(
        "--task",
        default="实现邮箱登录并评估认证模块影响",
    )
    parser.add_argument("--budget-tokens", type=int, default=2000)
    parser.add_argument("--output", default="")
    parser.add_argument(
        "--template-only",
        action="store_true",
        help="不调用 MCP，直接输出空评分模板",
    )
    args = parser.parse_args(argv)
    from datetime import UTC, datetime

    generated_at = datetime.now(UTC).isoformat()
    if args.template_only:
        tasks = build_tasks(
            project_id=args.project_id,
            module=args.module,
            file_path=args.file,
            requirement_id=args.requirement,
            task_text=args.task,
            budget_tokens=args.budget_tokens,
        )
        results = [task for task, _ in tasks]
    else:
        if not args.api_key:
            parser.error("非 --template-only 模式需要 --api-key 或 MCP_API_KEY 环境变量")
        results = asyncio.run(_run_eval(args))
    report = render_report(results, project_id=args.project_id, generated_at=generated_at)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(report)
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
