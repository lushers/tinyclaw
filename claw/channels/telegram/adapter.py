"""
claw/channels/telegram/adapter.py - Telegram 渠道适配器（v2）

v2 改进（借鉴 nanobot TelegramChannel）：
  - 继承新版 ChannelPlugin（allowlist ACL 支持）
  - send_typing()：发送"正在输入..."提示
  - 消息去重（通过基类 _is_duplicate）
  - _handle_update 使用基类 _handle_message() 辅助方法
  - send() 使用长驻 bot 实例（懒加载，避免每次发消息都新建）
  - 修复原版 hasattr 检测回调类型的问题

安装：pip install python-telegram-bot>=20.0
"""

from __future__ import annotations

import logging
from typing import Callable, Optional, TYPE_CHECKING

from claw.channels.base import (
    ChannelCapabilities,
    ChannelPlugin,
    ChannelStatus,
    InboundMessage,
    OutboundMessage,
)

if TYPE_CHECKING:
    from claw.channels.bus import MessageBus

logger = logging.getLogger(__name__)


class TelegramChannel(ChannelPlugin):
    """
    Telegram 渠道适配器（v2）。

    用法：
        channel = TelegramChannel(
            token="123456:ABC-xyz...",
            account_id="mybot",
            allowlist=["*"],   # 允许所有用户；或填具体 user_id 白名单
        )
        # 注册到 Gateway 或 ChannelManager 后自动收发消息
    """

    def __init__(
        self,
        token: str,
        account_id: str = "",
        allowlist: Optional[list[str]] = None,
    ) -> None:
        super().__init__(allowlist=allowlist)
        self._token = token
        self._account_id = account_id or "telegram_bot"
        self._app = None      # telegram.ext.Application 实例（懒加载）
        self._bot = None      # telegram.Bot 实例（懒加载，复用连接）
        self._on_message: Optional[Callable] = None
        self._bus: Optional["MessageBus"] = None

    @property
    def channel_id(self) -> str:
        return "telegram"

    @property
    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            text=True, images=True, voice=True,
            threads=False, group_chat=True, reactions=True,
            streaming=False, typing_indicator=True,
        )

    # ==================== 核心方法 ====================

    async def send(self, message: OutboundMessage) -> None:
        """发送消息到 Telegram 用户/群（复用长驻 Bot 实例）。"""
        self._ensure_installed()
        from telegram.constants import ParseMode

        bot = await self._get_bot()
        parse_mode = None
        if message.parse_mode == "markdown":
            parse_mode = ParseMode.MARKDOWN_V2
        elif message.parse_mode == "html":
            parse_mode = ParseMode.HTML

        reply_to = int(message.reply_to_id) if message.reply_to_id else None

        await bot.send_message(
            chat_id=message.peer_id,
            text=message.text,
            reply_to_message_id=reply_to,
            parse_mode=parse_mode,
        )
        logger.debug("[Telegram] 已发送到 %s: %r", message.peer_id, message.text[:50])

    async def send_typing(self, peer_id: str) -> None:
        """发送"正在输入..."提示（借鉴 nanobot，Agent 处理期间调用）。"""
        self._ensure_installed()
        try:
            bot = await self._get_bot()
            await bot.send_chat_action(chat_id=peer_id, action="typing")
        except Exception as e:
            logger.debug("[Telegram] send_typing 失败（忽略）: %s", e)

    async def listen(
        self,
        on_message: Callable[[InboundMessage], None],
        *,
        bus: Optional["MessageBus"] = None,
    ) -> None:
        """启动 Telegram long-polling 循环，持续监听入站消息。"""
        self._ensure_installed()
        self._on_message = on_message
        self._bus = bus
        from telegram.ext import Application, MessageHandler, filters

        app = Application.builder().token(self._token).build()
        app.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, self._handle_update)
        )
        self._app = app

        logger.info("[Telegram] 开始轮询，account=%s", self._account_id)
        await app.run_polling(drop_pending_updates=True)

    async def get_status(self) -> ChannelStatus:
        """获取 Bot 信息，验证 token 是否有效。"""
        self._ensure_installed()
        try:
            bot = await self._get_bot()
            me = await bot.get_me()
            return ChannelStatus(
                channel_id=self.channel_id,
                connected=True,
                account_id=str(me.id),
                detail=f"@{me.username}",
            )
        except Exception as e:
            return ChannelStatus(channel_id=self.channel_id, connected=False, detail=str(e))

    async def start(self) -> None:
        await super().start()

    async def stop(self) -> None:
        if self._app:
            try:
                await self._app.stop()
                await self._app.shutdown()
            except Exception as e:
                logger.debug("[Telegram] stop 时出错（忽略）: %s", e)
        if self._bot:
            try:
                await self._bot.close()
            except Exception:
                pass
            self._bot = None
        await super().stop()

    # ==================== 内部方法 ====================

    async def _handle_update(self, update, context) -> None:
        """Telegram update handler → 调用基类 _handle_message 分发。"""
        if not (update.effective_message and update.effective_chat):
            return

        msg = update.effective_message
        chat = update.effective_chat
        from_user = msg.from_user

        sender_id = str(from_user.id) if from_user else str(chat.id)
        # sender_id|username 格式支持按用户名白名单
        if from_user and from_user.username:
            sender_id = f"{from_user.id}|{from_user.username}"

        await self._handle_message(
            sender_id=sender_id,
            peer_id=str(chat.id),
            text=msg.text or "",
            on_message=self._on_message,
            message_id=str(msg.message_id),
            reply_to_id=str(msg.reply_to_message.message_id) if msg.reply_to_message else None,
            metadata={
                "from_user_id": str(from_user.id) if from_user else None,
                "from_username": from_user.username if from_user else None,
                "chat_type": chat.type,
            },
            bus=self._bus,
        )

    async def _get_bot(self):
        """获取（或创建）长驻 Bot 实例。"""
        if self._bot is None:
            from telegram import Bot
            self._bot = Bot(token=self._token)
        return self._bot

    @staticmethod
    def _ensure_installed() -> None:
        try:
            import telegram  # noqa: F401
        except ImportError:
            raise ImportError(
                "python-telegram-bot 是 TelegramChannel 的必需依赖。"
                "安装命令：pip install python-telegram-bot>=20.0"
            )
