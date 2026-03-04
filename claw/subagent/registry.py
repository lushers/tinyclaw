"""
claw/subagent/registry.py - 子代理注册表

负责管理可被孵化的子 Agent，对应 OpenClaw 的 subagent-registry.ts。

设计：
- SubagentRegistry 维护 name -> Agent 映射
- 通过 contextvars 向工具传递当前 session_id（无需修改 SimpleFlow）
- spawn() 创建隔离的子会话，运行子 Agent，返回文本结果
"""

from __future__ import annotations

import contextvars
import logging
import uuid
from typing import TYPE_CHECKING, Optional

from tiny_adk import EventType

if TYPE_CHECKING:
    from tiny_adk import BaseAgent, SessionService
    from claw.hooks.registry import HookRegistry

logger = logging.getLogger(__name__)

# 当前 session_id 上下文变量，供 SpawnAgentTool 读取
current_session_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "current_session_id", default=None
)

MAX_SUBAGENT_DEPTH = 3


class SubagentRegistry:
    """
    管理可被动态孵化的子 Agent。

    用法：
        registry = SubagentRegistry(session_service)
        registry.register(math_agent, writer_agent)

        # 将 spawn_agent 工具加入宿主 Agent
        spawn_tool = registry.make_spawn_tool()
        host_agent = LlmAgent(..., tools=[spawn_tool, ...])
    """

    def __init__(self, session_service: "SessionService") -> None:
        self._agents: dict[str, "BaseAgent"] = {}
        self._session_service = session_service
        self._hooks: Optional["HookRegistry"] = None

    def register(self, *agents: "BaseAgent") -> "SubagentRegistry":
        """注册一个或多个可孵化的 Agent，返回 self 支持链式调用。"""
        for agent in agents:
            self._agents[agent.name] = agent
            logger.debug(f"[SubagentRegistry] Registered agent: {agent.name}")
        return self

    def set_hooks(self, hooks: "HookRegistry") -> None:
        """设置共享的 HookRegistry（子 Agent 使用相同的钩子）。"""
        self._hooks = hooks

    def available(self) -> list[str]:
        """返回已注册的 Agent 名称列表。"""
        return list(self._agents.keys())

    def make_spawn_tool(self, depth: int = 0) -> "SpawnAgentTool":
        """创建绑定到本注册表的 spawn_agent 工具。"""
        return SpawnAgentTool(registry=self, depth=depth)

    async def spawn(
        self,
        agent_name: str,
        message: str,
        parent_session_id: str,
        depth: int = 0,
    ) -> str:
        """
        孵化子代理并等待其完成，返回最终文本回复。

        Args:
            agent_name:         要孵化的 Agent 名称（必须已注册）
            message:            传给子代理的任务描述
            parent_session_id:  父会话 ID（用于构造子会话 ID）
            depth:              当前嵌套深度

        Returns:
            子代理的最终文本回复

        Raises:
            ValueError:         agent_name 未注册
            RuntimeError:       嵌套深度超限
        """
        if depth >= MAX_SUBAGENT_DEPTH:
            raise RuntimeError(
                f"Subagent nesting depth ({depth}) exceeds max ({MAX_SUBAGENT_DEPTH}). "
                "Possible infinite recursion."
            )

        agent = self._agents.get(agent_name)
        if not agent:
            available = self.available()
            raise ValueError(
                f"Unknown subagent '{agent_name}'. Available: {available}"
            )

        # 每次孵化使用独立的子会话，避免上下文污染
        sub_session_id = f"{parent_session_id}__sub__{agent_name}__{uuid.uuid4().hex[:6]}"
        await self._session_service.create_session("subagent", "system", sub_session_id)

        logger.info(
            f"[SubagentRegistry] Spawning '{agent_name}' "
            f"session={sub_session_id[:40]} depth={depth}"
        )

        # 延迟导入避免循环依赖
        from claw.runner.runner import ClawRunner

        runner = ClawRunner(
            "subagent",
            agent,
            self._session_service,
            hooks=self._hooks,
        )

        # 用 ContextVar 传播 session_id，供嵌套孵化使用
        token = current_session_id.set(sub_session_id)
        try:
            parts: list[str] = []
            async for event in runner.run_async(
                "system", sub_session_id, message, stream=False
            ):
                if (
                    event.event_type == EventType.MODEL_RESPONSE
                    and not getattr(event, "partial", False)
                    and event.content
                ):
                    parts.append(str(event.content))

            result = "\n".join(parts) if parts else "(subagent returned no response)"
            logger.info(
                f"[SubagentRegistry] '{agent_name}' done: {len(result)} chars"
            )
            return result
        finally:
            current_session_id.reset(token)


# ── SpawnAgentTool ─────────────────────────────────────────────────────────────

from tiny_adk import BaseTool
from pydantic import PrivateAttr


class SpawnAgentTool(BaseTool):
    """
    将子任务委托给指定 Agent 的工具。

    LLM 看到的是一个普通函数调用，内部执行子会话流程。
    """

    name: str = "spawn_agent"
    description: str = "Delegate a subtask to a specialized subagent and return its response."

    _registry: SubagentRegistry = PrivateAttr()
    _depth: int = PrivateAttr(default=0)

    def __init__(self, registry: SubagentRegistry, depth: int = 0, **kwargs):
        super().__init__(
            name="spawn_agent",
            description="Delegate a subtask to a specialized subagent and return its response.",
            **kwargs,
        )
        self._registry = registry
        self._depth = depth

    async def run_async(self, args: dict, context=None) -> str:
        agent_name = args.get("agent_name", "").strip()
        message = args.get("message", "").strip()

        if not agent_name:
            return "Error: agent_name is required"
        if not message:
            return "Error: message is required"

        # 从 ContextVar 获取父 session_id
        parent_sid = current_session_id.get() or "root"

        return await self._registry.spawn(
            agent_name=agent_name,
            message=message,
            parent_session_id=parent_sid,
            depth=self._depth + 1,
        )

    def to_function_declaration(self) -> dict:
        available = self._registry.available()
        agent_desc = " | ".join(available) if available else "none registered"
        return {
            "name": self.name,
            "description": (
                f"Delegate a subtask to a specialized subagent. "
                f"Available agents: [{agent_desc}]. "
                "Returns the subagent's final text response."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_name": {
                        "type": "string",
                        "enum": available,
                        "description": "Name of the subagent to spawn",
                    },
                    "message": {
                        "type": "string",
                        "description": "The task or question for the subagent",
                    },
                },
                "required": ["agent_name", "message"],
            },
        }
