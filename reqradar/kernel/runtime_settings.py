"""运行时系统配置读取（system_configs → 各服务 LLM 配置刷新）。

设置页保存的 LLM 模型/地址/温度/max_tokens 持久化在 ReqRadar 主库
`public.system_configs`（不保存明文 API Key）。cognitive-rt / output-service 启动时
读取一次，并在 BFF 保存设置后通过内部 reload 端点刷新，避免配置页与实际推理脱节。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import select

from reqradar.kernel.models import SystemConfig

LLM_SETTING_KEYS = (
    "llm.provider",
    "llm.model",
    "llm.base_url",
    "llm.temperature",
    "llm.max_tokens",
)


def read_llm_settings(sync_session_factory: Callable[[], Any] | None) -> dict[str, str]:
    """同步读取 system_configs 中已持久化的 LLM 配置（无表/无库时返回空字典）。"""
    if sync_session_factory is None:
        return {}
    try:
        with sync_session_factory() as session:
            rows = (
                session.execute(
                    select(SystemConfig).where(SystemConfig.config_key.in_(LLM_SETTING_KEYS))
                )
                .scalars()
                .all()
            )
            return {
                str(row.config_key): str(row.config_value)
                for row in rows
                if row.config_value is not None
            }
    except Exception:  # noqa: BLE001 - 配置读取失败时回退环境变量
        return {}
