"""MCP 可观测性：Prometheus 指标解析、轻量采样与 Trace 窗口统计。"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import case, func, select, text

from reqradar.kernel.models import MCPAccessKey, MCPToolCall

logger = logging.getLogger(__name__)

WINDOW_SECONDS = {"1h": 3600, "6h": 21600, "24h": 86400}
WINDOW_BUCKETS = {"1h": 300, "6h": 1800, "24h": 3600}
SEARCH_TOOLS = (
    "search_knowledge",
    "search_requirements",
    "search_project_knowledge",
    "get_project_knowledge",
    "analyze_impact_scope",
)
SEARCH_PHASES = (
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
    "orchestration",
)


# ---------------------------------------------------------------------------
# Prometheus 文本解析（复用 MemLake monitor 思路，不依赖 Prometheus Server）
# ---------------------------------------------------------------------------


@dataclass
class HistogramData:
    buckets: list[tuple[float, float]] = field(default_factory=list)
    sample_sum: float = 0.0
    sample_count: float = 0.0


@dataclass
class ParsedMetrics:
    counters: dict[str, list[tuple[dict[str, str], float]]] = field(default_factory=dict)
    histograms: dict[str, list[tuple[dict[str, str], HistogramData]]] = field(default_factory=dict)


def _split_top_level(text_value: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    in_quotes = False
    escaped = False
    for ch in text_value:
        if escaped:
            buf.append(ch)
            escaped = False
        elif ch == "\\" and in_quotes:
            buf.append(ch)
            escaped = True
        elif ch == '"':
            buf.append(ch)
            in_quotes = not in_quotes
        elif ch == "," and not in_quotes:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf))
    return parts


def _parse_labels(raw: str) -> dict[str, str]:
    labels: dict[str, str] = {}
    for part in _split_top_level(raw):
        key, sep, value = part.partition("=")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
            value = value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        if key:
            labels[key] = value
    return labels


def _histogram_of(pm: ParsedMetrics, base: str, labels: dict[str, str]) -> HistogramData:
    families = pm.histograms.setdefault(base, [])
    for lab, hist in families:
        if lab == labels:
            return hist
    hist = HistogramData()
    families.append((labels, hist))
    return hist


def parse_prom_text(text_value: str) -> ParsedMetrics:
    pm = ParsedMetrics()
    for line in text_value.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        tokens = line.split(" ", 1)
        if len(tokens) < 2:
            continue
        head, rest = tokens[0], tokens[1].strip()
        value_token = rest.split(" ", 1)[0]
        try:
            value = float(value_token)
        except ValueError:
            continue
        if math.isnan(value):
            continue
        if "{" in head:
            name, _, label_part = head.partition("{")
            labels = _parse_labels(label_part.rstrip("}"))
        else:
            name, labels = head, {}
        if name.endswith("_bucket"):
            base = name[: -len("_bucket")]
            le_raw = labels.pop("le", "+Inf")
            try:
                le = math.inf if le_raw in ("+Inf", "Inf") else float(le_raw)
            except ValueError:
                continue
            _histogram_of(pm, base, labels).buckets.append((le, value))
        elif name.endswith("_sum") or name.endswith("_count"):
            base = name[: -len("_sum")] if name.endswith("_sum") else name[: -len("_count")]
            hist = _histogram_of(pm, base, labels)
            if name.endswith("_sum"):
                hist.sample_sum = value
            else:
                hist.sample_count = value
        elif name.endswith("_total"):
            pm.counters.setdefault(name, []).append((labels, value))
    return pm


def sum_counter(pm: ParsedMetrics, name: str, **want: str) -> float:
    total = 0.0
    for labels, value in pm.counters.get(name, []):
        if all(labels.get(k) == v for k, v in want.items()):
            total += value
    return total


def counter_by_label(pm: ParsedMetrics, name: str, label: str, **want: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for labels, value in pm.counters.get(name, []):
        if not all(labels.get(k) == v for k, v in want.items()):
            continue
        key = labels.get(label)
        if key is not None:
            out[key] = out.get(key, 0.0) + value
    return out


def merge_histograms(items: list[HistogramData]) -> HistogramData:
    by_le: dict[float, float] = {}
    sample_sum = 0.0
    sample_count = 0.0
    for hist in items:
        for le, cum in hist.buckets:
            by_le[le] = by_le.get(le, 0.0) + cum
        sample_sum += hist.sample_sum
        sample_count += hist.sample_count
    return HistogramData(
        buckets=sorted(by_le.items()),
        sample_sum=sample_sum,
        sample_count=sample_count,
    )


def histogram_quantile(hist: HistogramData, q: float) -> float | None:
    if hist.sample_count <= 0 or not hist.buckets:
        return None
    rank = q * hist.sample_count
    prev_le, prev_cum = 0.0, 0.0
    for le, cum in sorted(hist.buckets):
        if cum >= rank:
            if math.isinf(le):
                return None
            if cum <= prev_cum:
                return le
            fraction = (rank - prev_cum) / (cum - prev_cum)
            return prev_le + fraction * (le - prev_le)
        prev_le, prev_cum = le, cum
    return None


def quantiles_ms(items: list[HistogramData]) -> dict[str, float | None]:
    merged = merge_histograms(items)
    out: dict[str, float | None] = {}
    for q in (0.5, 0.95, 0.99):
        value = histogram_quantile(merged, q)
        out[f"p{int(q * 100)}"] = round(value * 1000, 2) if value is not None else None
    out["count"] = int(merged.sample_count)
    return out


def _histograms_by_label(
    pm: ParsedMetrics, name: str, label: str
) -> dict[str, list[HistogramData]]:
    grouped: dict[str, list[HistogramData]] = {}
    for labels, hist in pm.histograms.get(name, []):
        key = labels.get(label) or "_all"
        grouped.setdefault(key, []).append(hist)
    return grouped


def _metric_service_snapshot(pm: ParsedMetrics) -> dict[str, Any]:
    tool_calls_total = sum(counter_by_label(pm, "reqradar_mcp_tool_calls_total", "tool").values())
    by_tool = counter_by_label(pm, "reqradar_mcp_tool_calls_total", "tool")
    by_status = counter_by_label(pm, "reqradar_mcp_tool_calls_total", "status")
    outcome_by_tool: dict[str, dict[str, float]] = {}
    for labels, value in pm.counters.get("reqradar_mcp_tool_outcome_total", []):
        tool = labels.get("tool") or "_unknown"
        outcome = labels.get("outcome") or "_unknown"
        outcome_by_tool.setdefault(tool, {})[outcome] = (
            outcome_by_tool.setdefault(tool, {}).get(outcome, 0.0) + value
        )
    by_outcome = counter_by_label(pm, "reqradar_mcp_tool_outcome_total", "outcome")
    duration_items = [
        hist for _, hist in pm.histograms.get("reqradar_mcp_tool_duration_seconds", [])
    ]
    duration_by_tool = {
        tool: quantiles_ms(items)
        for tool, items in _histograms_by_label(
            pm, "reqradar_mcp_tool_duration_seconds", "tool"
        ).items()
    }
    response_chars = quantiles_ms(
        [hist for _, hist in pm.histograms.get("reqradar_mcp_response_chars", [])]
    )
    returned_count = quantiles_ms(
        [hist for _, hist in pm.histograms.get("reqradar_mcp_returned_count", [])]
    )
    return {
        "tool_calls": {
            "total": tool_calls_total,
            "by_tool": by_tool,
            "by_status": by_status,
            "by_outcome": by_outcome,
            "by_tool_outcome": outcome_by_tool,
        },
        "tool_duration_ms": {"overall": quantiles_ms(duration_items), "by_tool": duration_by_tool},
        "response_chars": response_chars,
        "returned_count": returned_count,
    }


def _knowledge_snapshot(pm: ParsedMetrics) -> dict[str, Any]:
    phases = {
        phase: quantiles_ms(items)
        for phase, items in _histograms_by_label(
            pm, "memlake_search_phase_duration_seconds", "phase"
        ).items()
    }
    engines = {
        engine: quantiles_ms(items)
        for engine, items in _histograms_by_label(
            pm, "memlake_search_engine_duration_seconds", "engine"
        ).items()
    }
    embedding_duration = {
        op: quantiles_ms(items)
        for op, items in _histograms_by_label(
            pm, "memlake_embedding_duration_seconds", "op"
        ).items()
    }
    return {
        "search_phase_duration_ms": phases,
        "search_engine_duration_ms": engines,
        "embedding_calls": counter_by_label(pm, "memlake_embedding_calls_total", "op"),
        "embedding_duration_ms": embedding_duration,
        "rerank_fallback_total": sum_counter(pm, "memlake_rerank_fallback_total"),
        "approval_batches": counter_by_label(pm, "memlake_approval_batches_total", "status"),
        "reindex_tasks": counter_by_label(pm, "memlake_reindex_tasks_total", "status"),
        "vector_probe_path": counter_by_label(pm, "memlake_vector_probe_path_total", "path"),
    }


def _embedding_snapshot(pm: ParsedMetrics) -> dict[str, Any]:
    return {
        "embed_calls": sum_counter(pm, "memlake_embedding_embed_calls_total"),
        "rerank_calls": sum_counter(pm, "memlake_embedding_rerank_calls_total"),
        "endpoint_duration_ms": {
            op: quantiles_ms(items)
            for op, items in _histograms_by_label(
                pm, "memlake_embedding_endpoint_duration_seconds", "op"
            ).items()
        },
    }


def collect_local_metrics_text() -> str:
    try:
        from prometheus_client import generate_latest

        return generate_latest().decode("utf-8", errors="ignore")
    except Exception:  # noqa: BLE001
        return ""


async def _fetch_metrics_text(url: str, timeout: float = 2.0) -> str | None:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url)
        if resp.status_code == 200:
            return resp.text
    except Exception as exc:  # noqa: BLE001
        logger.debug("拉取 metrics 失败 url=%s error=%s", url, exc)
    return None


def _service_metric_urls() -> tuple[str, str]:
    knowledge_base = os.environ.get(
        "KNOWLEDGE_SERVICE_URL", "http://knowledge-service:8006"
    ).rstrip("/")
    embedding_base = os.environ.get("EMBEDDING_SERVICE_URL", "").rstrip("/")
    if not embedding_base:
        host = os.environ.get("EMBEDDING_HOST", "embedding")
        port = os.environ.get("EMBEDDING_PORT", "8001")
        embedding_base = f"http://{host}:{port}"
    return f"{knowledge_base}/metrics", f"{embedding_base}/metrics"


async def collect_metrics_snapshot() -> dict[str, Any]:
    knowledge_url, embedding_url = _service_metric_urls()
    knowledge_text, embedding_text = await asyncio.gather(
        _fetch_metrics_text(knowledge_url),
        _fetch_metrics_text(embedding_url),
        return_exceptions=False,
    )
    degraded: list[str] = []
    gateway = _metric_service_snapshot(parse_prom_text(collect_local_metrics_text()))
    if knowledge_text is None:
        degraded.append("knowledge-service")
        knowledge = _knowledge_snapshot(ParsedMetrics())
    else:
        knowledge = _knowledge_snapshot(parse_prom_text(knowledge_text))
    if embedding_text is None:
        degraded.append("embedding-service")
        embedding = _embedding_snapshot(ParsedMetrics())
    else:
        embedding = _embedding_snapshot(parse_prom_text(embedding_text))
    return {
        "timestamp": datetime.now(UTC).isoformat(),
        "gateway": gateway,
        "knowledge": knowledge,
        "embedding": embedding,
        "degraded_services": degraded,
    }


# ---------------------------------------------------------------------------
# 轻量内存采样器（无 Prometheus Server 时生成趋势；后续可替换 MetricsSource）
# ---------------------------------------------------------------------------


class MetricsSampler:
    def __init__(
        self, interval_seconds: float | None = None, retention_samples: int = 1440
    ) -> None:
        self.interval_seconds = max(
            5.0,
            float(
                interval_seconds
                if interval_seconds is not None
                else os.environ.get("MCP_METRICS_SAMPLE_INTERVAL_SECONDS", "60")
            ),
        )
        self._samples: deque[dict[str, Any]] = deque(maxlen=retention_samples)
        self._task: asyncio.Task | None = None
        self._running = False
        self._lock = asyncio.Lock()

    @property
    def running(self) -> bool:
        return self._running and self._task is not None and not self._task.done()

    async def sample_once(self) -> dict[str, Any] | None:
        try:
            snapshot = await collect_metrics_snapshot()
        except Exception as exc:  # noqa: BLE001
            logger.debug("指标采样失败: %s", exc)
            return None
        gateway = snapshot["gateway"]
        calls = gateway["tool_calls"]
        duration = gateway["tool_duration_ms"]["overall"]
        sample = {
            "ts": snapshot["timestamp"],
            "epoch": time.time(),
            "tool_calls_total": float(calls["total"]),
            "success": float(calls["by_outcome"].get("success", 0.0)),
            "degraded": float(calls["by_outcome"].get("degraded", 0.0)),
            "error": float(calls["by_outcome"].get("error", 0.0)),
            "p50_ms": duration.get("p50"),
            "p95_ms": duration.get("p95"),
            "p99_ms": duration.get("p99"),
            "by_tool": dict(calls.get("by_tool") or {}),
            "degraded_services": list(snapshot.get("degraded_services") or []),
        }
        async with self._lock:
            self._samples.append(sample)
        return sample

    async def _loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(self.interval_seconds)
                await self.sample_once()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("指标采样循环异常退出: %s", exc)

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._running = False
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    def raw_samples(self) -> list[dict[str, Any]]:
        return list(self._samples)

    def series(self, window: str = "1h") -> list[dict[str, Any]]:
        """将累计计数器快照转换为窗口内时间趋势（增量/速率）。"""
        if window not in WINDOW_SECONDS:
            raise ValueError("非法 window，合法值: 1h/6h/24h")
        cutoff = time.time() - WINDOW_SECONDS[window]
        raw = [s for s in self.raw_samples() if s["epoch"] >= cutoff]
        out: list[dict[str, Any]] = []
        prev: dict[str, Any] | None = None
        for sample in raw:
            if prev is None:
                calls_delta = 0.0
                success_delta = 0.0
                degraded_delta = 0.0
                error_delta = 0.0
                rate = 0.0
            else:
                dt = max(0.001, sample["epoch"] - prev["epoch"])
                calls_delta = max(0.0, sample["tool_calls_total"] - prev["tool_calls_total"])
                success_delta = max(0.0, sample["success"] - prev["success"])
                degraded_delta = max(0.0, sample["degraded"] - prev["degraded"])
                error_delta = max(0.0, sample["error"] - prev["error"])
                rate = calls_delta / (dt / 60.0)
            out.append(
                {
                    "ts": sample["ts"],
                    "calls": int(calls_delta),
                    "calls_per_min": round(rate, 3),
                    "success": int(success_delta),
                    "degraded": int(degraded_delta),
                    "error": int(error_delta),
                    "p50_ms": sample.get("p50_ms"),
                    "p95_ms": sample.get("p95_ms"),
                    "p99_ms": sample.get("p99_ms"),
                    "by_tool": sample.get("by_tool") or {},
                }
            )
            prev = sample
        return out


# ---------------------------------------------------------------------------
# Trace / Audit 窗口统计
# ---------------------------------------------------------------------------


def _window_bounds(window: str, now: datetime | None = None) -> dict[str, datetime]:
    if window not in WINDOW_SECONDS:
        raise ValueError("非法 window，合法值: 1h/6h/24h")
    end = now or datetime.now(UTC)
    if end.tzinfo is None:
        end = end.replace(tzinfo=UTC)
    seconds = WINDOW_SECONDS[window]
    start = end - timedelta(seconds=seconds)
    return {
        "start": start,
        "end": end,
        "prev_start": start - timedelta(seconds=seconds),
        "prev_end": start,
    }


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    index = (len(ordered) - 1) * q
    lower = int(math.floor(index))
    upper = int(math.ceil(index))
    if lower == upper:
        return round(ordered[lower], 3)
    weight = index - lower
    return round(ordered[lower] * (1 - weight) + ordered[upper] * weight, 3)


def _summarize_rows(rows: list[Any]) -> dict[str, Any]:
    durations = [float(r.duration_ms) for r in rows if getattr(r, "duration_ms", None) is not None]
    response_chars = [
        float(r.response_chars) for r in rows if getattr(r, "response_chars", None) is not None
    ]
    returned = [
        float(r.returned_count) for r in rows if getattr(r, "returned_count", None) is not None
    ]
    outcomes = [str(getattr(r, "outcome", "") or "") for r in rows]
    success = sum(1 for o in outcomes if o == "success")
    degraded = sum(1 for o in outcomes if o == "degraded")
    error = len(rows) - success - degraded
    total = len(rows)
    return {
        "total": total,
        "success": success,
        "degraded": degraded,
        "error": error,
        "success_rate": round(success * 100 / total, 2) if total else 0.0,
        "error_rate": round(error * 100 / total, 2) if total else 0.0,
        "degraded_rate": round(degraded * 100 / total, 2) if total else 0.0,
        "mean_ms": round(sum(durations) / len(durations), 3) if durations else None,
        "p50_ms": _percentile(durations, 0.5),
        "p95_ms": _percentile(durations, 0.95),
        "p99_ms": _percentile(durations, 0.99),
        "max_ms": round(max(durations), 3) if durations else None,
        "mean_response_chars": (
            round(sum(response_chars) / len(response_chars), 1) if response_chars else None
        ),
        "mean_returned_count": round(sum(returned) / len(returned), 2) if returned else None,
    }


def _has_sqlite(session: Any) -> bool:
    try:
        return session.bind.dialect.name == "sqlite"
    except Exception:  # noqa: BLE001
        return False


def _fetch_trace_rows(
    sync_factory: Any,
    start: datetime,
    end: datetime,
    *,
    tool_names: tuple[str, ...] | None = None,
) -> list[Any]:
    if sync_factory is None:
        return []
    with sync_factory() as session:
        stmt = select(
            MCPToolCall.tool_name,
            MCPToolCall.outcome,
            MCPToolCall.duration_ms,
            MCPToolCall.response_chars,
            MCPToolCall.returned_count,
            MCPToolCall.degraded_reason,
            MCPToolCall.detail,
            MCPToolCall.request_id,
            MCPToolCall.trace_id,
            MCPToolCall.error_code,
            MCPToolCall.error_message,
            MCPToolCall.created_at,
            MCPToolCall.project_id,
            MCPAccessKey.key_id.label("key_id"),
            MCPAccessKey.name.label("key_name"),
        ).outerjoin(MCPAccessKey, MCPToolCall.access_key_id == MCPAccessKey.id)
        if tool_names:
            stmt = stmt.where(MCPToolCall.tool_name.in_(list(tool_names)))
        if _has_sqlite(session):
            start_cmp = start.astimezone(UTC).replace(tzinfo=None)
            end_cmp = end.astimezone(UTC).replace(tzinfo=None)
            stmt = stmt.where(MCPToolCall.created_at >= start_cmp, MCPToolCall.created_at < end_cmp)
        else:
            stmt = stmt.where(MCPToolCall.created_at >= start, MCPToolCall.created_at < end)
        return list(session.execute(stmt.order_by(MCPToolCall.created_at.desc())).all())


def _is_postgres(session: Any) -> bool:
    try:
        return session.bind.dialect.name == "postgresql"
    except Exception:  # noqa: BLE001
        return False


def _summary_from_mapping(row: Any) -> dict[str, Any]:
    data = dict(row)
    total = int(data.get("total") or 0)
    success = int(data.get("success") or 0)
    degraded = int(data.get("degraded") or 0)
    error = int(data.get("error") or 0)

    def _num(key: str, digits: int = 3) -> float | None:
        value = data.get(key)
        return round(float(value), digits) if value is not None else None

    return {
        "total": total,
        "success": success,
        "degraded": degraded,
        "error": error,
        "success_rate": round(success * 100 / total, 2) if total else 0.0,
        "error_rate": round(error * 100 / total, 2) if total else 0.0,
        "degraded_rate": round(degraded * 100 / total, 2) if total else 0.0,
        "mean_ms": _num("mean_ms"),
        "p50_ms": _num("p50_ms"),
        "p95_ms": _num("p95_ms"),
        "p99_ms": _num("p99_ms"),
        "max_ms": _num("max_ms"),
        "mean_response_chars": _num("mean_response_chars", 1),
        "mean_returned_count": _num("mean_returned_count", 2),
    }


_TRACE_STATS_SQL = """
    count(*) AS total,
    count(*) FILTER (WHERE outcome = 'success') AS success,
    count(*) FILTER (WHERE outcome = 'degraded') AS degraded,
    count(*) FILTER (WHERE outcome = 'error') AS error,
    avg(duration_ms) AS mean_ms,
    percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) AS p50_ms,
    percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms,
    percentile_cont(0.99) WITHIN GROUP (ORDER BY duration_ms) AS p99_ms,
    max(duration_ms) AS max_ms,
    avg(response_chars) AS mean_response_chars,
    avg(returned_count) AS mean_returned_count
"""

_SEARCH_TOOL_SQL = ", ".join(f"'{name}'" for name in SEARCH_TOOLS)


def _pg_overview(sync_factory: Any, start: datetime, end: datetime) -> dict[str, Any]:
    """PG 侧 SQL 聚合（避免把窗口内全部审计行拉回进程计算分位数）。"""
    with sync_factory() as session:
        params = {"start": start, "end": end}
        overall_row = (
            session.execute(
                text(
                    f"SELECT {_TRACE_STATS_SQL} FROM mcp_tool_calls "
                    "WHERE created_at >= :start AND created_at < :end"
                ),
                params,
            )
            .mappings()
            .one()
        )
        by_tool_rows = (
            session.execute(
                text(
                    f"SELECT tool_name, {_TRACE_STATS_SQL} FROM mcp_tool_calls "
                    "WHERE created_at >= :start AND created_at < :end "
                    "GROUP BY tool_name ORDER BY count(*) DESC"
                ),
                params,
            )
            .mappings()
            .all()
        )
        by_key_rows = (
            session.execute(
                text(
                    f"SELECT ak.key_id AS key_id, coalesce(ak.name, '') AS key_name, "
                    f"{_TRACE_STATS_SQL} FROM mcp_tool_calls c "
                    "LEFT JOIN mcp_access_keys ak ON c.access_key_id = ak.id "
                    "WHERE c.created_at >= :start AND c.created_at < :end "
                    "GROUP BY ak.key_id, ak.name ORDER BY count(*) DESC"
                ),
                params,
            )
            .mappings()
            .all()
        )
    return {
        "overall": _summary_from_mapping(overall_row),
        "by_tool": [
            {"tool_name": str(row["tool_name"] or ""), **_summary_from_mapping(row)}
            for row in by_tool_rows
        ],
        "by_key": [
            {
                "key_id": str(row["key_id"] or ""),
                "key_name": str(row["key_name"] or ""),
                **_summary_from_mapping(row),
            }
            for row in by_key_rows
        ],
    }


def _trace_overview_rows(rows: list[Any]) -> dict[str, Any]:
    overall = _summarize_rows(rows)
    by_tool_group: dict[str, list[Any]] = {}
    by_key_group: dict[str, list[Any]] = {}
    for row in rows:
        by_tool_group.setdefault(str(row.tool_name or ""), []).append(row)
        key_id = str(getattr(row, "key_id", "") or "")
        by_key_group.setdefault(key_id, []).append(row)
    by_tool = [
        {"tool_name": name, **_summarize_rows(items)}
        for name, items in sorted(by_tool_group.items(), key=lambda kv: len(kv[1]), reverse=True)
    ]
    by_key = [
        {
            "key_id": key_id,
            "key_name": next((str(r.key_name) for r in items if getattr(r, "key_name", None)), ""),
            **_summarize_rows(items),
        }
        for key_id, items in sorted(by_key_group.items(), key=lambda kv: len(kv[1]), reverse=True)
    ]
    return {"overall": overall, "by_tool": by_tool, "by_key": by_key}


def build_key_usage(sync_factory: Any) -> dict[str, dict[str, Any]]:
    """按 MCP Key 聚合调用统计（供 Key 列表展示）。"""
    if sync_factory is None:
        return {}
    with sync_factory() as session:
        rows = session.execute(
            select(
                MCPAccessKey.key_id,
                func.count(MCPToolCall.id).label("call_count"),
                func.coalesce(
                    func.sum(case((MCPToolCall.outcome == "error", 1), else_=0)), 0
                ).label("error_count"),
                func.coalesce(
                    func.sum(case((MCPToolCall.outcome == "degraded", 1), else_=0)), 0
                ).label("degraded_count"),
                func.max(MCPToolCall.created_at).label("last_call_at"),
            )
            .select_from(MCPAccessKey)
            .outerjoin(MCPToolCall, MCPToolCall.access_key_id == MCPAccessKey.id)
            .group_by(MCPAccessKey.key_id)
        ).all()
    return {
        str(row.key_id): {
            "call_count": int(row.call_count or 0),
            "error_count": int(row.error_count or 0),
            "degraded_count": int(row.degraded_count or 0),
            "last_call_at": row.last_call_at.isoformat() if row.last_call_at else None,
        }
        for row in rows
    }


def _is_postgres_sync(sync_factory: Any) -> bool:
    try:
        engine = sync_factory.kw.get("bind") if hasattr(sync_factory, "kw") else None
        return getattr(getattr(engine, "dialect", None), "name", "") == "postgresql"
    except Exception:  # noqa: BLE001
        return False


def build_overview(
    sync_factory: Any, sampler: MetricsSampler, window: str = "1h"
) -> dict[str, Any]:
    bounds = _window_bounds(window)
    if sync_factory is not None and _is_postgres_sync(sync_factory):
        current = _pg_overview(sync_factory, bounds["start"], bounds["end"])
        previous = _pg_overview(sync_factory, bounds["prev_start"], bounds["prev_end"])
    else:
        current_rows = _fetch_trace_rows(sync_factory, bounds["start"], bounds["end"])
        previous_rows = _fetch_trace_rows(sync_factory, bounds["prev_start"], bounds["prev_end"])
        current = _trace_overview_rows(current_rows)
        previous = _trace_overview_rows(previous_rows)
    return {
        "window": window,
        "start": bounds["start"].isoformat(),
        "end": bounds["end"].isoformat(),
        "current": current["overall"],
        "previous": previous["overall"],
        "by_tool": current["by_tool"],
        "by_key": current["by_key"],
        "series": sampler.series(window),
        "sampler_running": sampler.running,
    }


def _slow_call_payload(row: Any) -> dict[str, Any]:
    detail = row.detail if isinstance(getattr(row, "detail", None), dict) else {}
    timing = detail.get("search_timing_ms")
    return {
        "timestamp": row.created_at.isoformat() if getattr(row, "created_at", None) else "",
        "request_id": getattr(row, "request_id", None) or "",
        "trace_id": getattr(row, "trace_id", None) or "",
        "key_id": getattr(row, "key_id", None) or "",
        "key_name": getattr(row, "key_name", None) or "",
        "tool_name": row.tool_name,
        "outcome": row.outcome or ("success" if getattr(row, "success", True) else "error"),
        "duration_ms": row.duration_ms,
        "response_chars": getattr(row, "response_chars", 0) or 0,
        "returned_count": getattr(row, "returned_count", 0) or 0,
        "candidates_total": detail.get("candidates_total"),
        "returned": detail.get("returned"),
        "degraded_reason": getattr(row, "degraded_reason", None),
        "rerank_status": detail.get("rerank_status"),
        "search_timing_ms": timing if isinstance(timing, dict) else None,
        "error_code": getattr(row, "error_code", None),
        "error_message": getattr(row, "error_message", None),
    }


def _pg_search_performance(
    sync_factory: Any,
    bounds: dict[str, datetime],
    *,
    window: str,
    slow_limit: int,
) -> dict[str, Any]:
    bucket_seconds = WINDOW_BUCKETS[window]
    params = {"start": bounds["start"], "end": bounds["end"]}
    prev_params = {"start": bounds["prev_start"], "end": bounds["prev_end"]}
    phase_values_sql = ",\n".join(
        f"('{phase}', CASE WHEN json_typeof(detail->'search_timing_ms'->'{phase}') = 'number' "
        f"THEN (detail->'search_timing_ms'->>'{phase}')::double precision END)"
        for phase in SEARCH_PHASES
    )
    with sync_factory() as session:
        current_overall = _summary_from_mapping(
            session.execute(
                text(
                    f"SELECT {_TRACE_STATS_SQL} FROM mcp_tool_calls "
                    f"WHERE tool_name IN ({_SEARCH_TOOL_SQL}) "
                    "AND created_at >= :start AND created_at < :end"
                ),
                params,
            )
            .mappings()
            .one()
        )
        previous_overall = _summary_from_mapping(
            session.execute(
                text(
                    f"SELECT {_TRACE_STATS_SQL} FROM mcp_tool_calls "
                    f"WHERE tool_name IN ({_SEARCH_TOOL_SQL}) "
                    "AND created_at >= :start AND created_at < :end"
                ),
                prev_params,
            )
            .mappings()
            .one()
        )
        by_tool_rows = (
            session.execute(
                text(
                    f"SELECT tool_name, {_TRACE_STATS_SQL} FROM mcp_tool_calls "
                    f"WHERE tool_name IN ({_SEARCH_TOOL_SQL}) "
                    "AND created_at >= :start AND created_at < :end "
                    "GROUP BY tool_name ORDER BY count(*) DESC"
                ),
                params,
            )
            .mappings()
            .all()
        )
        phase_rows = (
            session.execute(
                text(
                    "WITH scoped AS ("
                    "  SELECT detail FROM mcp_tool_calls "
                    f"  WHERE tool_name IN ({_SEARCH_TOOL_SQL}) "
                    "  AND created_at >= :start AND created_at < :end"
                    ") "
                    "SELECT phase, count(value) AS sample_count, "
                    "percentile_cont(0.5) WITHIN GROUP (ORDER BY value) AS p50_ms, "
                    "percentile_cont(0.95) WITHIN GROUP (ORDER BY value) AS p95_ms "
                    "FROM scoped CROSS JOIN LATERAL (VALUES "
                    f"{phase_values_sql}"
                    ") AS pv(phase, value) GROUP BY phase"
                ),
                params,
            )
            .mappings()
            .all()
        )
        series_rows = (
            session.execute(
                text(
                    "SELECT date_bin("
                    "  make_interval(secs => :bucket_seconds), created_at, "
                    "  TIMESTAMPTZ '2000-01-01 00:00:00+00'"
                    ") AS bucket_start, count(*) AS sample_count, "
                    "percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) AS p50_ms, "
                    "percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms "
                    "FROM mcp_tool_calls "
                    f"WHERE tool_name IN ({_SEARCH_TOOL_SQL}) "
                    "AND created_at >= :start AND created_at < :end "
                    "GROUP BY bucket_start ORDER BY bucket_start"
                ),
                {**params, "bucket_seconds": bucket_seconds},
            )
            .mappings()
            .all()
        )
        slow_rows = (
            session.execute(
                text(
                    "SELECT c.created_at, c.request_id, c.trace_id, c.tool_name, c.outcome, "
                    "c.duration_ms, c.response_chars, c.returned_count, c.degraded_reason, "
                    "c.detail, c.error_code, c.error_message, "
                    "ak.key_id AS key_id, ak.name AS key_name "
                    "FROM mcp_tool_calls c "
                    "LEFT JOIN mcp_access_keys ak ON c.access_key_id = ak.id "
                    f"WHERE c.tool_name IN ({_SEARCH_TOOL_SQL}) "
                    "AND c.created_at >= :start AND c.created_at < :end "
                    "ORDER BY c.duration_ms DESC, c.created_at DESC "
                    "LIMIT :slow_limit"
                ),
                {**params, "slow_limit": slow_limit},
            )
            .mappings()
            .all()
        )

    by_tool = {str(row["tool_name"] or ""): _summary_from_mapping(row) for row in by_tool_rows}
    phases = {phase: {"sample_count": 0, "p50_ms": None, "p95_ms": None} for phase in SEARCH_PHASES}
    for row in phase_rows:
        phase = str(row["phase"])
        if phase in phases:
            phases[phase] = {
                "sample_count": int(row["sample_count"] or 0),
                "p50_ms": round(float(row["p50_ms"]), 3) if row["p50_ms"] is not None else None,
                "p95_ms": round(float(row["p95_ms"]), 3) if row["p95_ms"] is not None else None,
            }
    series = [
        {
            "bucket_start": (
                row["bucket_start"].isoformat()
                if hasattr(row["bucket_start"], "isoformat")
                else str(row["bucket_start"])
            ),
            "sample_count": int(row["sample_count"] or 0),
            "p50_ms": round(float(row["p50_ms"]), 3) if row["p50_ms"] is not None else None,
            "p95_ms": round(float(row["p95_ms"]), 3) if row["p95_ms"] is not None else None,
        }
        for row in series_rows
    ]
    slow_calls = []
    for row in slow_rows:
        detail = row["detail"] if isinstance(row["detail"], dict) else {}
        timing = detail.get("search_timing_ms")
        slow_calls.append(
            {
                "timestamp": row["created_at"].isoformat() if row["created_at"] else "",
                "request_id": row["request_id"] or "",
                "trace_id": row["trace_id"] or "",
                "key_id": row["key_id"] or "",
                "key_name": row["key_name"] or "",
                "tool_name": row["tool_name"],
                "outcome": row["outcome"] or "success",
                "duration_ms": row["duration_ms"],
                "response_chars": int(row["response_chars"] or 0),
                "returned_count": int(row["returned_count"] or 0),
                "candidates_total": detail.get("candidates_total"),
                "returned": detail.get("returned"),
                "degraded_reason": row["degraded_reason"],
                "rerank_status": detail.get("rerank_status"),
                "search_timing_ms": timing if isinstance(timing, dict) else None,
                "error_code": row["error_code"],
                "error_message": row["error_message"],
            }
        )
    return {
        "window": window,
        "start": bounds["start"].isoformat(),
        "end": bounds["end"].isoformat(),
        "current": {
            "overall": current_overall,
            "by_tool": by_tool,
            "phases": phases,
            "series": series,
        },
        "previous": {"overall": previous_overall},
        "slow_calls": slow_calls,
    }


def build_search_performance(
    sync_factory: Any,
    window: str = "1h",
    slow_limit: int = 20,
) -> dict[str, Any]:
    if window not in WINDOW_SECONDS:
        raise ValueError("非法 window，合法值: 1h/6h/24h")
    slow_limit = max(1, min(int(slow_limit), 50))
    bounds = _window_bounds(window)
    if sync_factory is not None and _is_postgres_sync(sync_factory):
        return _pg_search_performance(sync_factory, bounds, window=window, slow_limit=slow_limit)
    current_rows = _fetch_trace_rows(
        sync_factory, bounds["start"], bounds["end"], tool_names=SEARCH_TOOLS
    )
    previous_rows = _fetch_trace_rows(
        sync_factory, bounds["prev_start"], bounds["prev_end"], tool_names=SEARCH_TOOLS
    )
    current_overall = _summarize_rows(current_rows)
    previous_overall = _summarize_rows(previous_rows)
    by_tool_group: dict[str, list[Any]] = {}
    phase_values: dict[str, list[float]] = {phase: [] for phase in SEARCH_PHASES}
    for row in current_rows:
        by_tool_group.setdefault(str(row.tool_name or ""), []).append(row)
        detail = row.detail if isinstance(getattr(row, "detail", None), dict) else {}
        timing = detail.get("search_timing_ms")
        if isinstance(timing, dict):
            for phase, value in timing.items():
                if phase in phase_values and isinstance(value, (int, float)):
                    phase_values[phase].append(float(value))
    by_tool = {
        name: _summarize_rows(items)
        for name, items in sorted(by_tool_group.items(), key=lambda kv: len(kv[1]), reverse=True)
    }
    phases = {
        phase: {
            "sample_count": len(values),
            "p50_ms": _percentile(values, 0.5),
            "p95_ms": _percentile(values, 0.95),
        }
        for phase, values in phase_values.items()
    }
    # 时间桶趋势（按窗口 bucket 聚合）
    bucket_seconds = WINDOW_BUCKETS[window]
    buckets: dict[int, list[Any]] = {}
    for row in current_rows:
        created = getattr(row, "created_at", None)
        if created is None:
            continue
        ts = created if created.tzinfo else created.replace(tzinfo=UTC)
        epoch = int(ts.timestamp())
        bucket = epoch - (epoch % bucket_seconds)
        buckets.setdefault(bucket, []).append(row)
    series = []
    for bucket in sorted(buckets):
        summary = _summarize_rows(buckets[bucket])
        series.append(
            {
                "bucket_start": datetime.fromtimestamp(bucket, tz=UTC).isoformat(),
                "sample_count": summary["total"],
                "p50_ms": summary["p50_ms"],
                "p95_ms": summary["p95_ms"],
            }
        )
    slow_sorted = sorted(
        current_rows,
        key=lambda r: (float(r.duration_ms or 0), str(r.created_at or "")),
        reverse=True,
    )[:slow_limit]
    return {
        "window": window,
        "start": bounds["start"].isoformat(),
        "end": bounds["end"].isoformat(),
        "current": {
            "overall": current_overall,
            "by_tool": by_tool,
            "phases": phases,
            "series": series,
        },
        "previous": {"overall": previous_overall},
        "slow_calls": [_slow_call_payload(r) for r in slow_sorted],
    }
