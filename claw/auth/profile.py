"""
claw/auth/profile.py - 多 Auth Profile 轮换

对应 OpenClaw src/agents/auth-profiles/
支持多 API Key 配置，失败时自动切换，并对失效 key 设置 cooldown。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class AuthProfile:
    """单个 API 认证凭据 + 运行时 cooldown 状态。"""

    api_key: str
    provider: str = "openai"           # openai / anthropic / gemini / ollama
    api_base: Optional[str] = None     # 自定义 endpoint
    label: str = ""                    # 人类可读标签（调试用）

    # 运行时状态（不参与比较/序列化）
    _cooldown_until: float = field(default=0.0, repr=False, compare=False)

    def in_cooldown(self) -> bool:
        return time.time() < self._cooldown_until

    def set_cooldown(self, seconds: float = 60.0) -> None:
        self._cooldown_until = time.time() + seconds

    def clear_cooldown(self) -> None:
        self._cooldown_until = 0.0

    @property
    def masked_key(self) -> str:
        """显示脱敏的 key（调试日志用）"""
        return f"{self.api_key[:8]}...{self.api_key[-4:]}" if len(self.api_key) > 12 else "***"

    def __repr__(self) -> str:
        status = "cooldown" if self.in_cooldown() else "active"
        return f"AuthProfile(label={self.label!r}, provider={self.provider!r}, status={status})"


class AuthProfileStore:
    """
    多 Auth Profile 管理器：round-robin 轮换 + cooldown 跳过。

    对应 OpenClaw resolveAuthProfileOrder / advanceAuthProfile / isProfileInCooldown。

    用法：
        store = AuthProfileStore([
            AuthProfile(api_key="key-1", label="primary"),
            AuthProfile(api_key="key-2", label="backup"),
        ])
        profile = store.current()   # 当前可用 profile
        profile = store.advance()   # 标记当前为 cooldown，切换到下一个
    """

    def __init__(self, profiles: list[AuthProfile]) -> None:
        if not profiles:
            raise ValueError("At least one AuthProfile is required")
        self._profiles = list(profiles)
        self._index = 0

    def current(self) -> Optional[AuthProfile]:
        """返回当前可用的 profile（跳过 cooldown 中的）。"""
        for i in range(len(self._profiles)):
            p = self._profiles[(self._index + i) % len(self._profiles)]
            if not p.in_cooldown():
                self._index = (self._index + i) % len(self._profiles)
                return p
        return None  # 所有 profile 均在 cooldown

    def advance(self, cooldown_seconds: float = 60.0) -> Optional[AuthProfile]:
        """
        将当前 profile 标记为 cooldown，切换到下一个可用 profile。
        对应 OpenClaw advanceAuthProfile。
        """
        current = self.current()
        if current:
            current.set_cooldown(cooldown_seconds)
        self._index = (self._index + 1) % len(self._profiles)
        return self.current()

    def all_in_cooldown(self) -> bool:
        return self.current() is None

    def apply_to_llm(self, llm) -> None:
        """将当前 profile 的凭据应用到 LLM 实例。"""
        profile = self.current()
        if profile is None:
            raise RuntimeError("All auth profiles are in cooldown")
        if hasattr(llm, "api_key"):
            llm.api_key = profile.api_key
        if profile.api_base and hasattr(llm, "api_base"):
            llm.api_base = profile.api_base

    def __len__(self) -> int:
        return len(self._profiles)

    def __repr__(self) -> str:
        active = sum(1 for p in self._profiles if not p.in_cooldown())
        return f"AuthProfileStore(total={len(self._profiles)}, active={active})"
