"""
claw/routing/session_key.py - 会话键管理

对应 OpenClaw src/routing/session-key.ts
SessionKey 是路由与持久化的统一标识符，格式：channel:account:peer
它将渠道来源编码到 session_id 中，确保同一用户在同一渠道的对话连续。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class SessionKey:
    """
    会话键，唯一标识一个对话会话。

    格式：{channel_id}:{account_id}:{peer_id}
    示例：telegram:bot123:user456
          discord:bot789:channel012

    对应 OpenClaw：agentId:channel:accountId:peerId（简化版，不含 agentId）
    agentId 通过路由解析独立处理。
    """

    channel_id: str    # 渠道（telegram / discord / slack）
    account_id: str    # 机器人账号 ID
    peer_id: str       # 对话方 ID（用户/群/频道）

    def __str__(self) -> str:
        return f"{self.channel_id}:{self.account_id}:{self.peer_id}"

    @classmethod
    def from_string(cls, key: str) -> "SessionKey":
        """从字符串解析 SessionKey。"""
        parts = key.split(":", 2)
        if len(parts) != 3:
            raise ValueError(f"Invalid session key format: {key!r} (expected channel:account:peer)")
        return cls(channel_id=parts[0], account_id=parts[1], peer_id=parts[2])

    @classmethod
    def from_inbound(cls, msg: object) -> "SessionKey":
        """从 InboundMessage 创建 SessionKey。"""
        return cls(
            channel_id=msg.channel_id,
            account_id=msg.account_id,
            peer_id=msg.peer_id,
        )
