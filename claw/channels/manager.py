"""
claw/channels/manager.py - 渠道管理器

借鉴 nanobot ChannelManager 的设计：
  - 集中管理渠道生命周期（注册、启动、停止）
  - 渠道加载失败（ImportError / 连接错误）不崩溃，仅警告
  - 出站消息统一经过此处分发到对应渠道
  - 支持过滤中间进度消息（send_progress）和工具提示（send_tool_hints）
  - 支持 allowlist 校验（空白名单时拒绝启动）

用法（配合 MessageBus）：
    bus = MessageBus()
    manager = ChannelManager(bus, send_tool_hints=True, send_progress=False)
    manager.register(TelegramChannel(token="...", allowlist=["*"]))
    manager.register(DiscordChannel(token="..."))

    # 在 Gateway 或主循环中：
    await manager.start_all()   # 启动所有渠道 + 出站分发循环

用法（直接管理，不用 MessageBus）：
    manager = ChannelManager()
    manager.register(TelegramChannel(token="..."))
    channel = manager.get_channel("telegram")
    await channel.send(OutboundMessage(...))
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional, TYPE_CHECKING

from claw.channels.base import ChannelPlugin, OutboundMessage

if TYPE_CHECKING:
    from claw.channels.bus import MessageBus

logger = logging.getLogger(__name__)


class ChannelManager:
    """
    渠道管理器（借鉴 nanobot ChannelManager）。

    职责：
      1. 注册渠道（支持 add_channel / register 两种叫法）
      2. start_all() 并发启动所有渠道 + 出站消息分发循环
      3. stop_all() 优雅停止所有渠道
      4. _dispatch_outbound() 从 bus 消费出站消息并路由到对应渠道
      5. 校验 allowlist 配置（空白名单 → 启动前报错）
    """

    def __init__(
        self,
        bus: Optional["MessageBus"] = None,
        *,
        send_tool_hints: bool = True,
        send_progress: bool = False,
        validate_allowlist: bool = True,
    ) -> None:
        """
        Args:
            bus:               MessageBus 实例（不传则不启动出站分发循环）
            send_tool_hints:   是否向用户发送工具调用提示消息
            send_progress:     是否向用户发送中间进度消息
            validate_allowlist: 是否在 start_all 前校验 allowlist 配置
        """
        self._bus = bus
        self.send_tool_hints = send_tool_hints
        self.send_progress = send_progress
        self._validate_allowlist = validate_allowlist
        self.channels: dict[str, ChannelPlugin] = {}
        self._dispatch_task: Optional[asyncio.Task] = None

    # ── 注册 ──────────────────────────────────────────────────────

    def register(self, channel: ChannelPlugin) -> "ChannelManager":
        """注册渠道（支持链式调用）。"""
        self.channels[channel.channel_id] = channel
        logger.info("[ChannelManager] 注册渠道: %s", channel.channel_id)
        return self

    # add_channel 作为 register 的别名，保持与 Gateway 旧接口兼容
    add_channel = register

    def get_channel(self, channel_id: str) -> Optional[ChannelPlugin]:
        """按 channel_id 查找渠道实例。"""
        return self.channels.get(channel_id)

    # ── 生命周期 ──────────────────────────────────────────────────

    async def start_all(self) -> None:
        """
        并发启动所有渠道。

        流程：
          1. 校验 allowlist（如果启用）
          2. 启动出站消息分发循环（仅当 bus 存在时）
          3. 并发启动所有渠道（单个渠道失败不影响其他）
        """
        if not self.channels:
            logger.warning("[ChannelManager] 没有注册任何渠道")
            return

        if self._validate_allowlist:
            self._check_allowlist()

        if self._bus is not None:
            self._dispatch_task = asyncio.create_task(self._dispatch_outbound())
            logger.info("[ChannelManager] 出站分发循环已启动")

        tasks = [
            asyncio.create_task(self._start_channel(name, ch))
            for name, ch in self.channels.items()
        ]
        await asyncio.gather(*tasks, return_exceptions=True)

    async def stop_all(self) -> None:
        """停止所有渠道和出站分发循环。"""
        logger.info("[ChannelManager] 正在停止所有渠道...")

        if self._dispatch_task:
            self._dispatch_task.cancel()
            try:
                await self._dispatch_task
            except asyncio.CancelledError:
                pass
            self._dispatch_task = None

        for name, ch in self.channels.items():
            try:
                await ch.stop()
                logger.info("[ChannelManager] 已停止渠道: %s", name)
            except Exception as e:
                logger.error("[ChannelManager] 停止渠道 %s 时出错: %s", name, e)

    async def _start_channel(self, name: str, channel: ChannelPlugin) -> None:
        """
        启动单个渠道的完整监听循环，异常隔离（不影响其他渠道）。

        总线模式：调用 channel.listen(callback, bus=bus)，消息直接发布到 bus。
        无总线：  只调用 channel.start()（listen 由 Gateway 回调模式负责）。
        """
        logger.info("[ChannelManager] 正在启动渠道: %s", name)
        try:
            await channel.start()

            if self._bus is not None:
                # 总线模式：把入站消息发布到 bus，由 Dispatcher.run_from_bus() 消费
                async def _publish_to_bus(msg):
                    await self._bus.publish_inbound(msg)

                await channel.listen(_publish_to_bus, bus=self._bus)
            # else: 回调模式下 listen 由 Gateway._start_channel_callback 负责

        except Exception as e:
            logger.error("[ChannelManager] 渠道 %s 启动失败: %s", name, e, exc_info=True)

    # ── 出站分发 ──────────────────────────────────────────────────

    async def _dispatch_outbound(self) -> None:
        """
        出站消息分发循环（借鉴 nanobot ChannelManager._dispatch_outbound）。

        从 bus 持续消费出站消息，根据 OutboundMessage.channel_id 路由到对应渠道。
        支持过滤进度消息和工具提示消息。
        """
        assert self._bus is not None
        logger.info("[ChannelManager] 出站分发器已就绪")

        while True:
            try:
                msg: OutboundMessage = await asyncio.wait_for(
                    self._bus.consume_outbound(),
                    timeout=1.0,
                )

                # 过滤中间消息（借鉴 nanobot send_tool_hints / send_progress 逻辑）
                if msg.is_progress:
                    if msg.is_tool_hint and not self.send_tool_hints:
                        continue
                    if not msg.is_tool_hint and not self.send_progress:
                        continue

                # 路由到对应渠道
                channel = self.channels.get(msg.channel_id)
                if channel:
                    try:
                        await channel.send(msg)
                    except Exception as e:
                        logger.error(
                            "[ChannelManager] 向渠道 %s 发送消息失败: %s",
                            msg.channel_id, e,
                        )
                else:
                    logger.warning(
                        "[ChannelManager] 未知渠道 '%s'，可用渠道: %s",
                        msg.channel_id, list(self.channels.keys()),
                    )

            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                logger.info("[ChannelManager] 出站分发器已停止")
                break

    # ── 状态查询 ──────────────────────────────────────────────────

    async def get_status_all(self) -> dict[str, dict]:
        """获取所有渠道状态（异步）。"""
        result = {}
        for ch_id, ch in self.channels.items():
            try:
                status = await ch.get_status()
                result[ch_id] = {
                    "connected": status.connected,
                    "running": ch.is_running,
                    "account_id": status.account_id,
                    "detail": status.detail,
                }
            except Exception as e:
                result[ch_id] = {"connected": False, "running": ch.is_running, "error": str(e)}
        return result

    def get_status_sync(self) -> dict[str, dict]:
        """获取所有渠道运行状态（同步，不含连接检查）。"""
        return {
            ch_id: {"running": ch.is_running, "allowlist": ch.allowlist}
            for ch_id, ch in self.channels.items()
        }

    @property
    def enabled_channels(self) -> list[str]:
        """已注册的渠道 ID 列表。"""
        return list(self.channels.keys())

    # ── 内部校验 ──────────────────────────────────────────────────

    def _check_allowlist(self) -> None:
        """
        校验所有渠道的 allowlist 配置（借鉴 nanobot _validate_allow_from）。
        空白名单会拒绝所有消息，视为配置错误，启动前拒绝。
        """
        for name, ch in self.channels.items():
            if ch.allowlist == []:
                raise ValueError(
                    f'渠道 "{name}" 的 allowlist 为空（拒绝所有消息）。'
                    f'设置 allowlist=["*"] 允许所有人，或添加具体用户 ID。'
                )

    def __repr__(self) -> str:
        return (
            f"ChannelManager(channels={self.enabled_channels}, "
            f"send_progress={self.send_progress}, send_tool_hints={self.send_tool_hints})"
        )
