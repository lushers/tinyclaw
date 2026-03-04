"""
claw/channels/bus.py - 异步消息总线

借鉴 nanobot MessageBus 的发布/订阅模式。
用于解耦渠道层与 Agent 执行层：

  渠道 → bus.publish_inbound(msg) → asyncio.Queue
                                          ↓
                              Dispatcher.run_from_bus()
                                          ↓
                              bus.publish_outbound(reply)
                                          ↓
                   ChannelManager._dispatch_outbound() → channel.send()

与直接回调模式（原有 Dispatcher.dispatch）相比，优点：
  - 渠道和 Agent 完全解耦，可独立扩展
  - 出站消息统一经过 ChannelManager 过滤（progress / tool hints）
  - 多渠道共享同一 Agent，消息在队列中串行/并发处理均可
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from claw.channels.base import InboundMessage, OutboundMessage


class MessageBus:
    """
    基于 asyncio.Queue 的轻量消息总线。

    用法：
        bus = MessageBus()

        # 渠道侧（入站）
        await bus.publish_inbound(inbound_msg)

        # Dispatcher 侧（消费入站，发布出站）
        msg = await bus.consume_inbound()
        await bus.publish_outbound(reply)

        # ChannelManager 侧（消费出站，发给渠道）
        reply = await bus.consume_outbound()
        await channel.send(reply)
    """

    def __init__(self, maxsize: int = 0) -> None:
        """
        Args:
            maxsize: 队列最大容量，0 表示无限制。
        """
        self._inbound: asyncio.Queue[InboundMessage] = asyncio.Queue(maxsize)
        self._outbound: asyncio.Queue[OutboundMessage] = asyncio.Queue(maxsize)

    # ── 入站（渠道 → Agent） ──────────────────────────────────

    async def publish_inbound(self, msg: "InboundMessage") -> None:
        """渠道收到消息后发布到总线（非阻塞，除非队列已满）。"""
        await self._inbound.put(msg)

    async def consume_inbound(self) -> "InboundMessage":
        """消费下一条入站消息（阻塞直到可用）。"""
        return await self._inbound.get()

    def inbound_done(self) -> None:
        """标记当前入站任务完成（配合 join() 使用）。"""
        self._inbound.task_done()

    # ── 出站（Agent → 渠道） ─────────────────────────────────

    async def publish_outbound(self, msg: "OutboundMessage") -> None:
        """Agent 产生回复后发布到总线。"""
        await self._outbound.put(msg)

    async def consume_outbound(self) -> "OutboundMessage":
        """消费下一条出站消息（阻塞直到可用）。"""
        return await self._outbound.get()

    def outbound_done(self) -> None:
        """标记当前出站任务完成。"""
        self._outbound.task_done()

    # ── 状态查询 ─────────────────────────────────────────────

    @property
    def inbound_size(self) -> int:
        """当前入站队列中待处理消息数量。"""
        return self._inbound.qsize()

    @property
    def outbound_size(self) -> int:
        """当前出站队列中待发送消息数量。"""
        return self._outbound.qsize()

    def __repr__(self) -> str:
        return (
            f"MessageBus(inbound={self.inbound_size}, outbound={self.outbound_size})"
        )
