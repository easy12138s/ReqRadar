"""PromptAssembler — 纯确定性三层装配（不调用 ContextPipeline/LLM/工具）。

装配顺序：
1. 平台不可覆盖规则
2. 任务 Agent system_prompt
3. context_config 白名单可选片段 + 响应语言
4. 生效工具说明（ToolRegistry manifest 稳定排序）
5. 输出协议 + 模板提示片段

动态运行态数据/外部正文只进入 user/context 消息（带边界标记）。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from reqradar.cognitive_rt.prompts.platform_rules import build_platform_prefix, protocol_for

ASSEMBLER_VERSION = "a1"
ASSEMBLER_VERSIONS: tuple[str, ...] = ("a1",)

ALLOWED_PROMPT_SNIPPETS: dict[str, str] = {
    "evidence_first": "分析原则：先检索证据再下结论，结论必须绑定 evidence_id。",
    "risk_explicit": "分析原则：显式列出风险、假设与待确认问题。",
    "concise": "风格要求：结论简洁、可执行、避免复述输入。",
    "plan_actionable": "计划要求：步骤可执行、包含依赖、风险与验收标准。",
}

ALLOWED_LANGUAGES = {"zh-CN", "zh", "en"}

CONTEXT_BEGIN = "<<<REQRADAR_CONTEXT_BEGIN>>>"
CONTEXT_END = "<<<REQRADAR_CONTEXT_END>>>"


class FrozenVersionUnavailableError(RuntimeError):
    code = "FROZEN_VERSION_UNAVAILABLE"

    def __init__(self, kind: str, version: str) -> None:
        self.kind = kind
        self.version = version
        super().__init__(f"{kind} 冻结版本不可用: {version}")


@dataclass
class AssembledPrompt:
    system: str
    messages: list[dict[str, str]]
    prompt_hash: str
    assembler_version: str
    token_estimate: int
    effective_tools: list[str] = field(default_factory=list)
    degraded: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "system": self.system,
            "messages": list(self.messages),
            "prompt_hash": self.prompt_hash,
            "assembler_version": self.assembler_version,
            "token_estimate": self.token_estimate,
            "effective_tools": list(self.effective_tools),
            "degraded": self.degraded,
        }


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _tool_docs(effective_tools: list[str], tool_manifest: dict[str, dict[str, Any]] | None) -> str:
    if not effective_tools:
        return "## 生效工具\n本次没有可用工具（空工具集），不得调用任何工具。"
    manifest = tool_manifest or {}
    lines = ["## 生效工具（按名称稳定排序）"]
    for name in sorted(set(effective_tools)):
        meta = manifest.get(name) or {}
        desc = str(meta.get("description") or "").strip()
        lines.append(f"- {name}: {desc}" if desc else f"- {name}")
    return "\n".join(lines)


def _template_fragment(template: dict[str, Any] | None) -> str:
    if not template:
        return ""
    lines = [
        f"## 模板提示（{template.get('template_key')}/{template.get('template_version')}）",
        "必需章节：" + "、".join(template.get("required_sections") or []),
    ]
    optional = template.get("optional_sections") or []
    if optional:
        lines.append("可选章节：" + "、".join(optional))
    required_fields = template.get("required_frontmatter") or []
    if required_fields:
        lines.append("必需 Frontmatter 字段：" + "、".join(required_fields))
    return "\n".join(lines)


def build_system_prefix(
    *,
    task_role: str,
    agent_config: dict[str, Any] | None,
    effective_tools: list[str],
    tool_manifest: dict[str, dict[str, Any]] | None,
    template: dict[str, Any] | None = None,
    assembler_version: str = ASSEMBLER_VERSION,
) -> str:
    if assembler_version not in ASSEMBLER_VERSIONS:
        raise FrozenVersionUnavailableError("assembler", assembler_version)
    cfg = dict(agent_config or {})
    parts = [build_platform_prefix().strip()]
    system_prompt = str(cfg.get("system_prompt") or "").strip()
    if system_prompt:
        parts.append("## 任务配置\n" + system_prompt)
    context_config = cfg.get("context_config") or {}
    snippet_lines: list[str] = []
    if isinstance(context_config, dict):
        enabled = context_config.get("prompt_snippets") or context_config.get("snippets") or []
        if isinstance(enabled, list):
            for sid in enabled:
                if isinstance(sid, str) and sid in ALLOWED_PROMPT_SNIPPETS:
                    snippet_lines.append(ALLOWED_PROMPT_SNIPPETS[sid])
        lang = str(context_config.get("response_language") or "zh-CN")
        if lang in ALLOWED_LANGUAGES:
            if lang.startswith("en"):
                snippet_lines.append("Response language: English for natural language prose; keep JSON keys, template identifiers and tool names unchanged.")
            else:
                snippet_lines.append("响应语言：自然语言使用简体中文；JSON 字段名、模板标识与工具名保持固定英文标识。")
        # 其他未知/可执行配置全部忽略
    if snippet_lines:
        parts.append("## 可选提示片段\n" + "\n".join(snippet_lines))
    parts.append(_tool_docs(effective_tools, tool_manifest))
    fragment = _template_fragment(template)
    if fragment:
        parts.append(fragment)
    parts.append("## 输出协议\n" + protocol_for(task_role))
    return "\n\n".join(p for p in parts if p).strip() + "\n"


def _dynamic_context_block(
    *,
    task_role: str,
    run_type: str | None,
    dynamic_context: dict[str, Any] | None,
    context_pipeline_result: dict[str, Any] | None,
    pipeline_degraded: bool,
) -> dict[str, Any]:
    ctx = dict(dynamic_context or {})
    block: dict[str, Any] = {
        "task_role": task_role,
        "run_type": run_type,
        "degraded": bool(pipeline_degraded),
        "pipeline": context_pipeline_result if context_pipeline_result is not None else {},
    }
    if pipeline_degraded:
        block["pipeline_degraded_notice"] = "ContextPipeline 执行失败，已降级为空来源上下文，请谨慎推断。"
    # 动态数据与外部内容只放在 context 块内
    for key, value in ctx.items():
        if key == "system":
            continue
        block[key] = value
    return block


def _truncate_context(block: dict[str, Any], token_budget: int) -> str:
    serialized = json.dumps(block, ensure_ascii=False, sort_keys=True, default=str)
    max_chars = max(200, int(token_budget) * 4)
    if len(serialized) > max_chars:
        # 保留结构，截断最长文本字段
        trimmed = json.loads(serialized)
        for key in ("external_context", "context_pipeline", "session_inputs", "recent_messages", "tools"):
            if key in trimmed:
                value = trimmed[key]
                text = json.dumps(value, ensure_ascii=False, default=str)
                if len(text) > max_chars // 3:
                    trimmed[key] = text[: max_chars // 3] + "…[TRUNCATED]"
        serialized = json.dumps(trimmed, ensure_ascii=False, sort_keys=True, default=str)
        if len(serialized) > max_chars:
            serialized = serialized[:max_chars] + "…[TRUNCATED]"
    return serialized


class PromptAssembler:
    """纯确定性装配器；相同输入必然产生相同 system 与 prompt_hash。"""

    def assemble(
        self,
        *,
        task_role: str,
        agent_config: dict[str, Any] | None,
        effective_tools: list[str] | None = None,
        tool_manifest: dict[str, dict[str, Any]] | None = None,
        template: dict[str, Any] | None = None,
        dynamic_context: dict[str, Any] | None = None,
        context_pipeline_result: dict[str, Any] | None = None,
        pipeline_degraded: bool = False,
        token_budget: int = 8000,
        assembler_version: str = ASSEMBLER_VERSION,
        previous_messages: list[dict[str, str]] | None = None,
    ) -> AssembledPrompt:
        tools = sorted(set(effective_tools or []))
        system = build_system_prefix(
            task_role=task_role,
            agent_config=agent_config,
            effective_tools=tools,
            tool_manifest=tool_manifest,
            template=template,
            assembler_version=assembler_version,
        )
        block = _dynamic_context_block(
            task_role=task_role,
            run_type=(dynamic_context or {}).get("run_type") if dynamic_context else None,
            dynamic_context=dynamic_context,
            context_pipeline_result=context_pipeline_result,
            pipeline_degraded=pipeline_degraded,
        )
        serialized = _truncate_context(block, token_budget)
        user_content = f"{CONTEXT_BEGIN}\n{serialized}\n{CONTEXT_END}"
        messages: list[dict[str, str]] = [{"role": "system", "content": system}]
        for msg in previous_messages or []:
            if isinstance(msg, dict) and msg.get("role") in ("user", "assistant", "tool", "context"):
                messages.append({"role": str(msg["role"]), "content": str(msg.get("content") or "")})
        messages.append({"role": "user", "content": user_content})
        prompt_hash = hashlib.sha256(
            json.dumps(
                {"system": system, "messages": messages, "assembler_version": assembler_version},
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
        total_text = system + "\n" + user_content
        return AssembledPrompt(
            system=system,
            messages=messages,
            prompt_hash=prompt_hash,
            assembler_version=assembler_version,
            token_estimate=_estimate_tokens(total_text),
            effective_tools=tools,
            degraded=bool(pipeline_degraded),
        )
