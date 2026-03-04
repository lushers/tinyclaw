"""
claw/channels/base.py - 渠道插件抽象接口

对应 OpenClaw src/channels/plugins/types.plugin.ts ChannelPlugin。
每个消息渠道（Telegram/Discord/Slack 等）实现此接口，
路由层通过统一接口收发消息，无需关心具体渠道协议。

v2 改进（借鉴 nanobot）：
  - ChannelPlugin 添加 allowlist/is_allowed() ACL 机制
  - ChannelPlugin 添加 send_typing() 可选实现（Agent 处理中提示）
  - ChannelPlugin 添加 _running 状态标记
  - ChannelPlugin 添加 _handle_message() 辅助方法（ACL + 回调 + 总线）
  - InboundMessage 添加 sender_id（用于 ACL 检查）和 timestamp
  - OutboundMessage 添加 channel_id（出站路由）和 is_progress 标记
"""

from __future__ import annotations

import collections
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from claw.channels.bus import MessageBus

logger = logging.getLogger(__name__)


# ==================== 消息数据结构 ====================

@dataclass
class InboundMessage:
    """从渠道收到的入站消息，统一格式。"""
    channel_id: str           # 渠道标识（"telegram" / "discord" 等）
    peer_id: str              # 消息目标（群/频道 ID，用于回复路由）
    account_id: str           # 机器人账号 ID
    text: str                 # 消息文本
    sender_id: str = ""       # 消息发送者 ID（用于 ACL 检查）
    message_id: Optional[str] = None
    reply_to_id: Optional[str] = None  # 回复的消息 ID
    timestamp: datetime = field(default_factory=datetime.now)
    media: list[Any] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def session_key(self) -> str:
        """对应 OpenClaw SessionKey 格式：channel:account:peer"""
        return f"{self.channel_id}:{self.account_id}:{self.peer_id}"


@dataclass
class OutboundMessage:
    """向渠道发送的出站消息。"""
    peer_id: str
    text: str
    channel_id: str = ""             # 目标渠道（ChannelManager 路由用）
    reply_to_id: Optional[str] = None
    parse_mode: Optional[str] = None  # "markdown" / "html"
    is_progress: bool = False         # True = 中间进度消息（可被过滤）
    is_tool_hint: bool = False        # True = 工具提示消息（可被过滤）
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ChannelStatus:
    """渠道状态信息（用于 health check）。"""
    channel_id: str
    connected: bool
    account_id: Optional[str] = None
    detail: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


# ==================== 渠道能力声明 ====================

@dataclass
class ChannelCapabilities:
    """渠道支持的功能集合（对应 OpenClaw ChannelCapabilities）。"""
    text: bool = True
    images: bool = False
    voice: bool = False
    threads: bool = False        # 是否支持消息线程
    group_chat: bool = False     # 是否支持群组
    reactions: bool = False
    streaming: bool = False      # 是否支持流式输出
    typing_indicator: bool = False  # 是否支持"正在输入"提示


# ==================== 渠道插件接口 ====================

class ChannelPlugin(ABC):
    """
    渠道插件抽象基类（v2）。

    对应 OpenClaw ChannelPlugin<ResolvedAccount, Probe>。
    每个渠道实现三个核心能力：
      - send()         向渠道发送消息
      - listen()       开始监听入站消息（回调模式）
      - get_status()   检查渠道连接状态

    v2 新增：
      - allowlist      访问白名单（"*" 表示允许所有）
      - is_allowed()   ACL 检查（借鉴 nanobot BaseChannel）
      - send_typing()  发送"正在输入"提示（子类可覆盖）
      - _handle_message()  辅助方法：ACL + 创建 InboundMessage + 分发
      - is_running     运行状态

    示例实现参见 claw/channels/telegram/adapter.py。
    """

    def __init__(self, allowlist: Optional[list[str]] = None) -> None:
        """
        Args:
            allowlist: 允许访问的 sender_id 列表。
                       ["*"] 表示允许所有人（默认）。
                       [] 表示拒绝所有人（慎用）。
                       ["123456", "user_abc"] 表示白名单。
        """
        self.allowlist: list[str] = allowlist if allowlist is not None else ["*"]
        self._running: bool = False
        # 消息去重：最近 1000 条消息 ID（滚动窗口，借鉴 nanobot）
        self._seen_ids: collections.deque[str] = collections.deque(maxlen=1000)

    @property
    @abstractmethod
    def channel_id(self) -> str:
        """渠道唯一标识，如 "telegram"、"discord"、"slack"。"""

    @property
    def capabilities(self) -> ChannelCapabilities:
        """该渠道支持的能力（子类可覆盖）。"""
        return ChannelCapabilities()

    @abstractmethod
    async def send(self, message: OutboundMessage) -> None:
        """发送消息到渠道。"""

    @abstractmethod
    async def listen(
        self,
        on_message: Callable[[InboundMessage], None],
        *,
        bus: Optional["MessageBus"] = None,
    ) -> None:
        """
        开始监听入站消息（永久运行的 coroutine）。

        Args:
            on_message: 收到消息时调用（回调模式）。
            bus:        若提供，消息通过 _handle_message() 直接发布到 bus，
                        on_message 回调不会被调用。
        """

    async def send_typing(self, peer_id: str) -> None:
        """
        发送"正在输入"提示（可选实现）。
        子类根据平台能力覆盖此方法。
        """

    async def get_status(self) -> ChannelStatus:
        """检查渠道连接状态（可选实现）。"""
        return ChannelStatus(channel_id=self.channel_id, connected=False, detail="not implemented")

    async def start(self) -> None:
        """渠道启动钩子（可选：初始化连接、注册 webhook 等）。"""
        self._running = True

    async def stop(self) -> None:
        """渠道停止钩子（可选：断开连接、清理资源等）。"""
        self._running = False

    @property
    def is_running(self) -> bool:
        """渠道是否正在运行。"""
        return self._running

    # ── ACL ───────────────────────────────────────────────────────

    def is_allowed(self, sender_id: str) -> bool:
        """
        检查发送者是否被允许访问（借鉴 nanobot BaseChannel.is_allowed）。

        规则：
          - allowlist 为空 → 拒绝所有（配置错误警告）
          - allowlist 包含 "*" → 允许所有
          - 否则检查 sender_id 或其 "|" 分隔部分是否在白名单中
        """
        if not self.allowlist:
            logger.warning(
                "[%s] allowlist 为空，所有访问被拒绝。"
                "设置 allowlist=['*'] 允许所有人，或添加具体用户 ID。",
                self.channel_id,
            )
            return False
        if "*" in self.allowlist:
            return True
        sender_str = str(sender_id)
        # 支持 "id|username" 格式（兼容不同平台标识符）
        return sender_str in self.allowlist or any(
            part in self.allowlist for part in sender_str.split("|") if part
        )

    # ── 消息去重 ──────────────────────────────────────────────────

    def _is_duplicate(self, message_id: Optional[str]) -> bool:
        """
        检查消息是否已处理过（去重）。
        返回 True 表示重复，应忽略；返回 False 并记录该 ID。
        """
        if not message_id:
            return False
        if message_id in self._seen_ids:
            return True
        self._seen_ids.append(message_id)
        return False

    # ── 辅助方法 ──────────────────────────────────────────────────

    async def _handle_message(
        self,
        sender_id: str,
        peer_id: str,
        text: str,
        on_message: Callable[[InboundMessage], Any],
        *,
        message_id: Optional[str] = None,
        reply_to_id: Optional[str] = None,
        media: Optional[list[Any]] = None,
        metadata: Optional[dict[str, Any]] = None,
        bus: Optional["MessageBus"] = None,
    ) -> None:
        """
        处理入站消息的辅助方法（借鉴 nanobot BaseChannel._handle_message）。

        流程：
          1. ACL 检查（is_allowed）
          2. 消息去重
          3. 构建 InboundMessage
          4. 发布到 bus（如果提供）或调用 on_message 回调

        Args:
            sender_id:  发送者 ID（用于 ACL）
            peer_id:    消息所在的聊天/频道 ID（用于回复路由）
            text:       消息文本
            on_message: 消息回调（回调模式）
            message_id: 平台消息 ID（用于去重和回复）
            reply_to_id: 被回复的消息 ID
            media:      媒体文件列表
            metadata:   渠道特定元数据
            bus:        MessageBus（如果使用总线模式则优先发布到总线）
        """
        if not self.is_allowed(sender_id):
            logger.warning(
                "[%s] 拒绝来自 %s 的消息（不在白名单中）。"
                "将其添加到 allowlist 以授权访问。",
                self.channel_id, sender_id,
            )
            return

        if self._is_duplicate(message_id):
            logger.debug("[%s] 忽略重复消息 %s", self.channel_id, message_id)
            return

        msg = InboundMessage(
            channel_id=self.channel_id,
            peer_id=peer_id,
            account_id=getattr(self, "_account_id", self.channel_id),
            text=text,
            sender_id=sender_id,
            message_id=message_id,
            reply_to_id=reply_to_id,
            media=media or [],
            metadata=metadata or {},
        )

        if bus is not None:
            await bus.publish_inbound(msg)
        else:
            await on_message(msg)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(channel_id={self.channel_id!r}, running={self._running})"
