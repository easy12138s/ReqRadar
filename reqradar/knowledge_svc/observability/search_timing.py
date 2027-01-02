"""混合检索内部计时与请求作用域。

只承载进程内遥测，不读写数据库或网络，也不进入 MCP 出参。耗时使用秒计时、
毫秒保存；Prometheus 继续消费未舍入秒数。
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from reqradar.knowledge_svc.observability.metrics import SEARCH_PHASE_DURATION


@dataclass
class SearchTiming:
    """单次混合检索的阶段耗时与 Rerank 执行状态。"""

    phases_ms: dict[str, float | None] = field(default_factory=dict)
    rerank_status: str = "disabled"

    def observe(self, phase: str, seconds: float) -> None:
        """记录实际执行阶段的耗时，并保留现有 Prometheus phase 指标。"""
        self.phases_ms[phase] = round(seconds * 1000, 3)
        SEARCH_PHASE_DURATION.labels(phase=phase).observe(seconds)

    def skip(self, phase: str) -> None:
        """显式记录未执行阶段；null 与数值零语义不同。"""
        self.phases_ms[phase] = None


_CURRENT_TIMING: ContextVar[SearchTiming | None] = ContextVar("memlake_search_timing", default=None)


@contextmanager
def search_timing_scope(timing: SearchTiming) -> Iterator[SearchTiming]:
    """在当前 async 调用链中绑定 timing，退出时恢复前一个上下文。"""
    token = _CURRENT_TIMING.set(timing)
    try:
        yield timing
    finally:
        _CURRENT_TIMING.reset(token)


def current_search_timing() -> SearchTiming | None:
    """返回当前检索的 timing；直接调用或无作用域时为 None。"""
    return _CURRENT_TIMING.get()


OBSERVED_SEARCH_TOOLS = frozenset(
    {
        "search_similar_requirements",
        "search_code_snippets",
        "check_requirement_conflicts",
    }
)

_TIMING_FIELDS = (
    "hybrid_total",
    "recall",
    "embed",
    "vector",
    "fulltext",
    "fulltext_explain",
    "exact",
    "graph",
    "fuse",
    "rerank_stage",
    "rerank",
)


@dataclass
class SearchAuditTelemetry:
    """检索工具到审计中间件的一次调用遥测，不接收查询或排名内容。"""

    timing_ms: dict[str, float | None] = field(default_factory=dict)
    candidates_total: int | None = None
    returned: int | None = None
    degraded: bool | None = None
    rerank_status: str | None = None
    recorded: bool = False

    def finish(self, tool_duration_ms: float) -> dict[str, Any]:
        """补充检索外编排耗时，返回可合并进现有审计 detail 的字段。"""
        if not self.recorded:
            return {}
        timing = dict(self.timing_ms)
        hybrid_total = timing.get("hybrid_total")
        if hybrid_total is not None:
            orchestration_ms = round(max(0.0, tool_duration_ms - hybrid_total), 3)
            timing["orchestration"] = orchestration_ms
            SEARCH_PHASE_DURATION.labels(phase="orchestration").observe(orchestration_ms / 1000)
        detail: dict[str, Any] = {"search_timing_ms": timing}
        for key, value in (
            ("candidates_total", self.candidates_total),
            ("returned", self.returned),
            ("degraded", self.degraded),
            ("rerank_status", self.rerank_status),
        ):
            if value is not None:
                detail[key] = value
        return detail


_CURRENT_AUDIT: ContextVar[SearchAuditTelemetry | None] = ContextVar(
    "memlake_search_audit", default=None
)


