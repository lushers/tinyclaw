"""
claw/auto_reply/dispatch.py - 入站消息分发

对应 OpenClaw src/auto-reply/dispatch.ts dispatchInboundMessage。
将渠道收到的 InboundMessage 路由到正确的 Agent Runner，
并将 Agent 的流式回复通过渠道发送回去。

v2 改进（借鉴 nanobot）：
  - 新增 run_from_bus()：从 MessageBus 持续消费入站消息（总线模式）
  - 新增 send_typing 参数：Agent 执行前向渠道发送"正在输入"提示
  - dispatch() 支持将出站消息发布到 bus（而非直接 channel.send）
  - 总线模式下通过 ChannelManager 发送 typing indicator
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Optional

from claw.channels.base import InboundMessage, OutboundMessage
from claw.tools.builtin.message_tool import set_reply_fn, _active_reply_fn
from tiny_adk import EventType, SessionService
from claw.routing.session_key import SessionKey

if TYPE_CHECKING:
    from claw.channels.base import ChannelPlugin
    from claw.channels.bus import MessageBus
    from claw.channels.manager import ChannelManager
    from claw.routing.resolve_route import Router
    from claw.hooks.registry import HookRegistry

logger = logging.getLogger(__name__)


class Dispatcher:
    """
    入站消息分发器（v2）。

    支持两种运行模式：

    1. 回调模式（原有，向后兼容）：
       Gateway 调用 channel.listen(on_message)，收到消息后调用
       dispatcher.dispatch(msg, channel)，直接执行 Agent 并通过
       channel.send() 回复。

    2. 总线模式（新增，借鉴 nanobot）：
       调用 dispatcher.run_from_bus(bus, channel_manager)，
       从 bus 持续消费消息，执行 Agent 后将回复发布到
       bus.outbound（由 ChannelManager 负责实际发送）。

    两种模式均支持：
      - typing indicator（Agent 执行前向用户发送提示）
      - 会话自动创建（并发安全）
      - 生命周期 Hook 触发
    """

    def __init__(
        self,
        router: "Router",
        session_service: SessionService,
        hooks: Optional["HookRegistry"] = None,
        *,
        send_typing: bool = True,
    ) -> None:
        """
        Args:
            router:         消息路由器
            session_service: Session 服务
            hooks:          生命周期钩子注册表（可选）
            send_typing:    是否在 Agent 执行前发送"正在输入"提示
        """
        self._router = router
        self._session_service = session_service
        self._hooks = hooks
        self._send_typing = send_typing
        # 用于 Session 自动创建的锁（防止并发重复创建）
        self._session_create_locks: dict[str, asyncio.Lock] = {}

    # ==================== 回调模式（原有接口，向后兼容） ====================

    async def dispatch(
        self,
        message: InboundMessage,
        channel: "ChannelPlugin",
        *,
        bus: Optional["MessageBus"] = None,
    ) -> None:
        """
        分发单条入站消息，执行 Agent 并将回复发送回渠道（或发布到 bus）。

        通常在 asyncio.create_task 中调用（非阻塞）。

        Args:
            message: 入站消息
            channel: 消息来源渠道（回调模式下用于 send 和 typing）
            bus:     若提供，回复将发布到 bus.outbound（总线模式出站）
        """
        key = SessionKey.from_inbound(message)
        session_id = str(key)
        user_id = message.peer_id

        if self._hooks:
            await self._hooks.emit(
                "message_received",
                session_id=session_id,
                channel_id=message.channel_id,
                text=message.text,
            )

        runner = self._router.resolve(key)
        if runner is None:
            logger.warning("[Dispatcher] 未找到 Runner: %s，消息丢弃", key)
            return

        await self._ensure_session(runner.app_name, user_id, session_id)

        # 发送"正在输入"提示（借鉴 nanobot）
        if self._send_typing:
            try:
                await channel.send_typing(message.peer_id)
            except Exception as e:
                logger.debug("[Dispatcher] send_typing 失败（忽略）: %s", e)

        # 注入 MessageTool 回调：让 Agent 可通过 message 工具主动推送消息
        async def _push_message(content: str) -> None:
            outbound = OutboundMessage(
                peer_id=message.peer_id,
                text=content,
                channel_id=message.channel_id,
                is_progress=True,
            )
            if bus is not None:
                await bus.publish_outbound(outbound)
            else:
                await channel.send(outbound)

        _reply_token = set_reply_fn(_push_message)

        reply_parts: list[str] = []
        try:
            async for event in runner.run_async(user_id, session_id, message.text):
                if (
                    event.event_type == EventType.MODEL_RESPONSE
                    and not getattr(event, "partial", False)
                    and event.content
                ):
                    reply_parts.append(str(event.content))

            if reply_parts:
                reply_text = "\n".join(reply_parts)
                outbound = OutboundMessage(
                    peer_id=message.peer_id,
                    text=reply_text,
                    channel_id=message.channel_id,
                    reply_to_id=message.message_id,
                )

                if bus is not None:
                    # 总线模式：发布到 outbound，由 ChannelManager 发送
                    await bus.publish_outbound(outbound)
                else:
                    # 回调模式：直接通过渠道发送
                    await channel.send(outbound)

                if self._hooks:
                    await self._hooks.emit(
                        "message_sent",
                        session_id=session_id,
                        text=reply_text,
                        channel_id=channel.channel_id,
                    )

        except Exception as e:
            logger.error("[Dispatcher] 处理 %s 时出错: %s", key, e, exc_info=True)
        finally:
            _active_reply_fn.reset(_reply_token)

    # ==================== 总线模式（新增接口） ====================

    async def run_from_bus(
        self,
        bus: "MessageBus",
        channel_manager: "ChannelManager",
        *,
        concurrency: int = 10,
    ) -> None:
        """
        从 MessageBus 持续消费入站消息并处理（总线模式主循环）。

        借鉴 nanobot 的 Bus-based 消费架构，每条消息在独立 Task 中处理，
        通过 semaphore 控制并发数。

        Args:
            bus:             MessageBus 实例
            channel_manager: ChannelManager（用于获取渠道发送 typing）
            concurrency:     最大并发处理任务数（默认 10）

        用法：
            asyncio.create_task(dispatcher.run_from_bus(bus, manager))
        """
        sem = asyncio.Semaphore(concurrency)
        logger.info("[Dispatcher] 总线消费模式已启动（并发上限=%d）", concurrency)

        while True:
            try:
                msg: InboundMessage = await asyncio.wait_for(
                    bus.consume_inbound(), timeout=1.0
                )
                channel = channel_manager.get_channel(msg.channel_id)
                if channel is None:
                    logger.warning(
                        "[Dispatcher] 找不到渠道 '%s'，消息丢弃", msg.channel_id
                    )
                    continue

                async def _process(m: InboundMessage, ch: "ChannelPlugin") -> None:
                    async with sem:
                        await self.dispatch(m, ch, bus=bus)

                asyncio.create_task(_process(msg, channel))

            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                logger.info("[Dispatcher] 总线消费模式已停止")
                break
            except Exception as e:
                logger.error("[Dispatcher] run_from_bus 异常: %s", e, exc_info=True)

    # ==================== 内部方法 ====================

    async def _ensure_session(self, app_name: str, user_id: str, session_id: str) -> None:
        """确保 session 存在，并发安全地创建。"""
        if session_id not in self._session_create_locks:
            self._session_create_locks[session_id] = asyncio.Lock()

        async with self._session_create_locks[session_id]:
            existing = await self._session_service.get_session(app_name, user_id, session_id)
            if existing is None:
                await self._session_service.create_session(app_name, user_id, session_id)
                logger.debug("[Dispatcher] 已创建 session: %s", session_id)
