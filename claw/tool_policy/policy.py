"""
claw/tool_policy/policy.py - 工具策略管道

对应 OpenClaw src/agents/tool-policy-pipeline.ts
通过 allow/deny 列表多层过滤工具集，支持全局策略 + per-agent 策略叠加。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from tiny_adk import BaseTool


@dataclass
class ToolPolicy:
    """
    工具 allow/deny 策略。

    allow: None = 全部允许；list[str] = 只允许这些名称
    deny:  始终排除这些名称（在 allow 之后应用）

    示例：
        ToolPolicy.allow_only("web_search", "get_weather")  # 只允许这两个
        ToolPolicy.deny_list("exec", "write")               # 禁止这两个
        ToolPolicy.full_access()                            # 全部允许
    """

    allow: Optional[list[str]] = None
    deny: list[str] = field(default_factory=list)
    label: str = ""   # 调试标签

    @classmethod
    def allow_only(cls, *names: str, label: str = "") -> "ToolPolicy":
        return cls(allow=list(names), label=label)

    @classmethod
    def deny_list(cls, *names: str, label: str = "") -> "ToolPolicy":
        return cls(deny=list(names), label=label)

    @classmethod
    def full_access(cls) -> "ToolPolicy":
        return cls(label="full_access")

    def __repr__(self) -> str:
        parts = []
        if self.allow is not None:
            parts.append(f"allow={self.allow}")
        if self.deny:
            parts.append(f"deny={self.deny}")
        label = f" [{self.label}]" if self.label else ""
        return f"ToolPolicy({', '.join(parts) or 'full_access'}){label}"


def apply_policy(tools: list[BaseTool], policy: ToolPolicy) -> list[BaseTool]:
    """将单个 ToolPolicy 应用到工具列表。"""
    result = tools
    if policy.allow is not None:
        allow_set = set(policy.allow)
        result = [t for t in result if t.name in allow_set]
    if policy.deny:
        deny_set = set(policy.deny)
        result = [t for t in result if t.name not in deny_set]
    return result


def apply_policy_pipeline(
    tools: list[BaseTool],
    policies: list[ToolPolicy],
) -> list[BaseTool]:
    """
    多层策略管道：依次应用每个 ToolPolicy，工具集逐步收窄。
    对应 OpenClaw applyToolPolicyPipeline。

    示例：
        tools = apply_policy_pipeline(all_tools, [
            global_policy,      # 全局策略
            agent_policy,       # agent 级别策略
            group_policy,       # 群组级别策略
        ])
    """
    result = tools
    for policy in policies:
        result = apply_policy(result, policy)
    return result
