"""定价快照匹配与多币种成本估算。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.kernel.models import LLMPricingSnapshot
from reqradar.llm.contracts import Usage


@dataclass
class CostEstimate:
    pricing_snapshot_id: str | None
    currency: str | None
    input_cost: float | None
    output_cost: float | None
    cached_input_cost: float | None
    reasoning_cost: float | None
    total_cost: float | None
    cost_source: str = "estimated"
    cost_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "pricing_snapshot_id": self.pricing_snapshot_id,
            "currency": self.currency,
            "input_cost": self.input_cost,
            "output_cost": self.output_cost,
            "cached_input_cost": self.cached_input_cost,
            "reasoning_cost": self.reasoning_cost,
            "total_cost": self.total_cost,
            "cost_source": self.cost_source,
            "cost_reason": self.cost_reason,
        }


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _field(snapshot: Any, name: str, default: Any = None) -> Any:
    if isinstance(snapshot, dict):
        return snapshot.get(name, default)
    return getattr(snapshot, name, default)


def match_pricing_snapshot(
    snapshots: list[Any], started_at: datetime
) -> Any | None:
    """按调用开始时间匹配生效中的定价快照；多个命中取最新生效。"""
    at = _aware(started_at) or datetime.now(UTC)
    matches: list[tuple[datetime, datetime, Any]] = []
    for snap in snapshots:
        effective_from = _aware(_field(snap, "effective_from"))
        if effective_from is None or effective_from > at:
            continue
        effective_to = _aware(_field(snap, "effective_to"))
        if effective_to is not None and at >= effective_to:
            continue
        created_at = _aware(_field(snap, "created_at")) or effective_from
        matches.append((effective_from, created_at, snap))
    if not matches:
        return None
    matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return matches[0][2]


async def select_pricing_snapshot(
    session: AsyncSession,
    model_id: UUID | str,
    started_at: datetime,
) -> LLMPricingSnapshot | None:
    """从数据库按模型与调用开始时间匹配定价快照。"""
    model_uuid = model_id if isinstance(model_id, UUID) else UUID(str(model_id))
    rows = list(
        (
            await session.execute(
                select(LLMPricingSnapshot).where(LLMPricingSnapshot.model_id == model_uuid)
            )
        )
        .scalars()
        .all()
    )
    matched = match_pricing_snapshot(rows, started_at)
    if matched is not None and not isinstance(matched, LLMPricingSnapshot):
        return None
    return matched


def _price_per_1k(tokens: int | None, price: float | None) -> float | None:
    if tokens is None or not tokens:
        return 0.0
    if price is None:
        return None
    return round((float(tokens) / 1000.0) * float(price), 10)


def estimate_cost(
    usage: Usage | dict[str, Any],
    snapshot: Any | None,
    *,
    cost_source: str = "estimated",
    provider_reported_total: float | None = None,
) -> CostEstimate:
    """按快照估算成本；未知定价返回 total_cost=None 且 cost_source=estimated。"""
    if cost_source == "provider_reported" and provider_reported_total is not None:
        currency = _field(snapshot, "currency") if snapshot is not None else None
        snapshot_id = _field(snapshot, "id") if snapshot is not None else None
        return CostEstimate(
            pricing_snapshot_id=str(snapshot_id) if snapshot_id else None,
            currency=currency,
            input_cost=None,
            output_cost=None,
            cached_input_cost=None,
            reasoning_cost=None,
            total_cost=round(float(provider_reported_total), 10),
            cost_source="provider_reported",
            cost_reason=None,
        )
    parsed_usage = usage if isinstance(usage, Usage) else Usage.from_dict(usage)
    if snapshot is None:
        return CostEstimate(
            pricing_snapshot_id=None,
            currency=None,
            input_cost=None,
            output_cost=None,
            cached_input_cost=None,
            reasoning_cost=None,
            total_cost=None,
            cost_source="estimated",
            cost_reason="no_pricing_snapshot",
        )
    snapshot_id = _field(snapshot, "id")
    currency = _field(snapshot, "currency")
    if bool(_field(snapshot, "is_free", False)):
        return CostEstimate(
            pricing_snapshot_id=str(snapshot_id) if snapshot_id else None,
            currency=currency,
            input_cost=0.0,
            output_cost=0.0,
            cached_input_cost=0.0,
            reasoning_cost=0.0,
            total_cost=0.0,
            cost_source="estimated",
            cost_reason="free_model",
        )
    input_price = _field(snapshot, "input_price_per_1k")
    output_price = _field(snapshot, "output_price_per_1k")
    cached_price = _field(snapshot, "cached_input_price_per_1k")
    reasoning_price = _field(snapshot, "reasoning_price_per_1k")
    if input_price is None or output_price is None:
        return CostEstimate(
            pricing_snapshot_id=str(snapshot_id) if snapshot_id else None,
            currency=currency,
            input_cost=None,
            output_cost=None,
            cached_input_cost=None,
            reasoning_cost=None,
            total_cost=None,
            cost_source="estimated",
            cost_reason="incomplete_pricing",
        )
    # 供应商 input/completion tokens 已包含 cached/reasoning 子集，先拆分再计费避免重复。
    cached_tokens = max(int(parsed_usage.cached_input_tokens or 0), 0)
    reasoning_tokens = max(int(parsed_usage.reasoning_tokens or 0), 0)
    billable_input_tokens = max(int(parsed_usage.input_tokens or 0) - cached_tokens, 0)
    billable_output_tokens = max(int(parsed_usage.output_tokens or 0) - reasoning_tokens, 0)
    input_cost = _price_per_1k(billable_input_tokens, input_price)
    output_cost = _price_per_1k(billable_output_tokens, output_price)
    cached_cost = _price_per_1k(
        cached_tokens,
        cached_price if cached_price is not None else input_price,
    )
    reasoning_cost = _price_per_1k(
        reasoning_tokens,
        reasoning_price if reasoning_price is not None else output_price,
    )
    components = [input_cost, output_cost, cached_cost, reasoning_cost]
    if any(component is None for component in components):
        return CostEstimate(
            pricing_snapshot_id=str(snapshot_id) if snapshot_id else None,
            currency=currency,
            input_cost=input_cost,
            output_cost=output_cost,
            cached_input_cost=cached_cost,
            reasoning_cost=reasoning_cost,
            total_cost=None,
            cost_source="estimated",
            cost_reason="incomplete_pricing",
        )
    total = round(sum(float(component or 0.0) for component in components), 10)
    return CostEstimate(
        pricing_snapshot_id=str(snapshot_id) if snapshot_id else None,
        currency=currency,
        input_cost=input_cost,
        output_cost=output_cost,
        cached_input_cost=cached_cost,
        reasoning_cost=reasoning_cost,
        total_cost=total,
        cost_source="estimated",
        cost_reason=None,
    )
