"""Event Bus — 支持内存模式与 Redis Stream 模式。"""

from __future__ import annotations

import json
import logging
import os
from collections import defaultdict
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass
class BusMessage:
    """总线消息。"""

    channel: str
    data: dict
    message_id: str = ""


class InMemoryEventBus:
    """事件总线 — 内存模式 + Redis Stream 双模式。"""

    def __init__(self, max_len: int = 10000, redis_url: str = "") -> None:
        """初始化事件总线。

        Args:
            max_len: 每个 channel 的最大消息数
            redis_url: Redis 连接地址，为空时使用内存模式
        """
        self._max_len = max_len
        self._redis_url = redis_url or os.environ.get("REDIS_URL", "")
        self._redis = None
        self._channels: dict[str, list[BusMessage]] = defaultdict(list)
        self._subscribers: dict[str, list[object]] = defaultdict(list)
        self._connected = False
        self._message_counter = 0

    async def connect(self) -> None:
        """连接 Redis，失败时降级为内存模式。"""
        if not self._redis_url:
            logger.warning("Redis URL 未配置，使用内存模式")
            return
        try:
            import redis.asyncio as aioredis

            self._redis = aioredis.from_url(self._redis_url, decode_responses=True)
            await self._redis.ping()
            self._connected = True
            logger.info("EventBus Redis 连接成功: %s", self._redis_url)
        except Exception as e:
            logger.warning("EventBus Redis 连接失败，降级为内存模式: %s", e)
            self._redis = None
            self._connected = False

    async def publish(
        self,
        channel: str = "",
        message: BusMessage | None = None,
        event_record: object | None = None,
    ) -> str:
        """发布事件到总线。

        支持两种调用方式：
          1. publish(channel="...", message=BusMessage(...)) — 新接口
          2. publish(event_record=obj) — 兼容旧接口（从 event_record 提取 channel）

        Returns:
            消息 ID
        """
        if message is None and event_record is not None:
            session_id = getattr(event_record, "session_id", "unknown")
            # 去掉 events: 前缀，使 xadd key 为 reqradar:events:{session_id}，与 BFF 订阅端一致
            channel = f"{session_id}"
            event_type = getattr(event_record, "event_type", "")
            event_level = getattr(event_record, "event_level", "")
            message = BusMessage(
                channel=channel,
                data={
                    "event_id": getattr(event_record, "event_id", ""),
                    "event_type": (
                        event_type.value if hasattr(event_type, "value") else str(event_type)
                    ),
                    "level": (
                        event_level.value if hasattr(event_level, "value") else str(event_level)
                    ),
                    "session_id": str(session_id),
                    "producer": getattr(event_record, "producer", ""),
                    "sequence": getattr(event_record, "sequence", 0),
                    "timestamp": str(getattr(event_record, "timestamp", "")),
                    "payload": getattr(event_record, "payload", {}),
                },
                message_id=self._next_message_id(),
            )
        elif message is None:
            logger.warning("publish 调用缺少 message 或 event_record")
            return ""

        msg = message
        if not msg.message_id:
            msg.message_id = self._next_message_id()

        # Redis 已连接时不再在进程内保留全量 channel 消息，避免长期运行内存增长
        if not (self._connected and self._redis):
            self._channels[channel].append(msg)
            if len(self._channels[channel]) > self._max_len:
                self._channels[channel] = self._channels[channel][-self._max_len :]

        for subscriber in self._subscribers.get(channel, []):
            if hasattr(subscriber, "on_message"):
                try:
                    await subscriber.on_message(msg)
                except Exception as e:
                    logger.warning("订阅者处理消息失败: %s", e)

        if self._connected and self._redis:
            try:
                await self._redis.xadd(
                    "reqradar:events:%s" % channel,
                    {"data": json.dumps(msg.data, default=str)},
                )
            except Exception as e:
                logger.warning("Redis xadd 失败: %s", e)

        return msg.message_id

    def _next_message_id(self) -> str:
        self._message_counter += 1
        return f"msg-{self._message_counter}"

    def subscribe(self, channel: str, subscriber: object) -> None:
        """订阅频道。"""
        self._subscribers[channel].append(subscriber)

    def unsubscribe(self, channel: str, subscriber: object) -> None:
        """取消订阅。"""
        if subscriber in self._subscribers.get(channel, []):
            self._subscribers[channel].remove(subscriber)

    def get_messages(self, channel: str) -> list[BusMessage]:
        """获取频道的所有消息。"""
        return list(self._channels.get(channel, []))

    def get_message_count(self, channel: str) -> int:
        """获取频道的消息数量。"""
        return len(self._channels.get(channel, []))

    def clear(self) -> None:
        """清除所有消息和订阅。"""
        self._channels.clear()
        self._subscribers.clear()

    async def close(self) -> None:
        """关闭 Redis 连接。"""
        if self._redis:
            await self._redis.close()
