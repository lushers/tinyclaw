"""
claw/routing/resolve_route.py - 路由解析

对应 OpenClaw src/routing/resolve-route.ts resolveAgentRoute。
根据 SessionKey 解析应由哪个 Agent Runner 处理消息。

路由匹配优先级（从高到低，对应 OpenClaw）：
  1. exact peer   精确用户匹配（peer_id）
  2. account      账号匹配（同渠道所有用户）
  3. channel      渠道匹配（telegram / discord）
  4. default      兜底默认 runner
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional, TYPE_CHECKING

from .session_key import SessionKey

if TYPE_CHECKING:
    from claw.runner.runner import ClawRunner

logger = logging.getLogger(__name__)


@dataclass
class RouteRule:
    """单条路由规则。"""
    runner: "ClawRunner"
    peer_id: Optional[str] = None       # 精确 peer 匹配（最高优先级）
    account_id: Optional[str] = None    # 账号匹配
    channel_id: Optional[str] = None    # 渠道匹配
    label: str = ""

    def matches(self, key: SessionKey) -> bool:
        if self.peer_id and self.peer_id != key.peer_id:
            return False
        if self.account_id and self.account_id != key.account_id:
            return False
        if self.channel_id and self.channel_id != key.channel_id:
            return False
        return True

    @property
    def specificity(self) -> int:
        """规则具体程度（越高越优先匹配）。"""
        return (
            (4 if self.peer_id else 0)
            + (2 if self.account_id else 0)
            + (1 if self.channel_id else 0)
        )

    def __repr__(self) -> str:
        parts = [f"runner={self.runner.agent.name!r}"]
        if self.peer_id:
            parts.append(f"peer={self.peer_id!r}")
        if self.account_id:
            parts.append(f"account={self.account_id!r}")
        if self.channel_id:
            parts.append(f"channel={self.channel_id!r}")
        return f"RouteRule({', '.join(parts)})"


class Router:
    """
    消息路由器：根据 SessionKey 找到对应的 ClawRunner。

    用法：
        router = Router(default_runner=main_runner)
        router.add(RouteRule(runner=admin_runner, peer_id="admin_user_123"))
        router.add(RouteRule(runner=telegram_runner, channel_id="telegram"))

        runner = router.resolve(session_key)
        if runner:
            async for event in runner.run_async(...):
                ...
    """

    def __init__(self, default_runner: Optional["ClawRunner"] = None) -> None:
        self._rules: list[RouteRule] = []
        self._default = default_runner

    def add(self, rule: RouteRule) -> "Router":
        """添加路由规则（按 specificity 自动排序）。"""
        self._rules.append(rule)
        self._rules.sort(key=lambda r: r.specificity, reverse=True)
        return self

    def set_default(self, runner: "ClawRunner") -> "Router":
        self._default = runner
        return self

    def resolve(self, key: SessionKey) -> Optional["ClawRunner"]:
        """解析 SessionKey，返回匹配的 Runner。"""
        for rule in self._rules:
            if rule.matches(key):
                logger.debug(f"[Router] {key} → {rule}")
                return rule.runner
        if self._default:
            logger.debug(f"[Router] {key} → default runner")
            return self._default
        logger.warning(f"[Router] No route found for {key}")
        return None

    def __repr__(self) -> str:
        return f"Router(rules={len(self._rules)}, default={self._default is not None})"
