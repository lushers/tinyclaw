"""
claw/hooks/registry.py - 生命周期钩子系统

对应 OpenClaw 的 PluginHookName 系统（src/plugins/types.ts），
OpenClaw 有 26 个钩子，Phase 1 实现 10 个核心钩子。

设计原则：
- 钩子处理器可以是同步或异步函数
- 多个处理器按优先级顺序调用（priority 越小越先）
- 任意处理器异常不影响其他处理器执行（错误隔离）
- before_* 钩子处理器返回非 None 值可以中断后续流程（拦截模式）
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

# ==================== 钩子名称定义 ====================
# Phase 1: 10 个核心钩子（对应 OpenClaw 26 个钩子的关键子集）
# Phase 2 扩展: subagent_spawning, subagent_ended, gateway_start/stop 等

HOOK_NAMES: frozenset[str] = frozenset([
    # --- Agent 生命周期 ---
    "before_agent_start",    # Agent 开始执行前。可返回 str 跳过 LLM 调用（类似 before_agent_callback）
    "agent_end",             # Agent 执行完成后（无论成功/失败）

    # --- LLM 交互 ---
    "before_model_resolve",  # 解析 model/provider 前。可返回 (model, provider) 覆盖
    "before_prompt_build",   # 构建系统提示词前。可返回 str 注入额外内容到 system_prompt
    "llm_input",             # LLM 请求发送前（可观测/日志）
    "llm_output",            # LLM 响应到达后（可观测/日志）

    # --- 工具调用 ---
    "before_tool_call",      # 工具执行前。可返回结果跳过实际执行（mock/审计）
    "after_tool_call",       # 工具执行后。可返回修改后的结果

    # --- 消息流 ---
    "message_received",      # 渠道收到入站消息（Phase 3 渠道接入后使用）
    "message_sent",          # 消息发送到渠道后
])


@dataclass
class HookHandler:
    """单个钩子处理器的元数据"""
    handler: Callable
    priority: int = 0        # 越小越先执行
    plugin_id: str = ""      # 来自哪个插件（用于调试）


@dataclass
class HookContext:
    """
    钩子调用上下文，传入每个处理器。
    对应 OpenClaw 各 hook 的 context 参数。
    """
    hook_name: str
    session_id: Optional[str] = None
    agent_name: Optional[str] = None
    data: dict[str, Any] = field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)


class HookRegistry:
    """
    生命周期钩子注册表

    对应 OpenClaw 的 registerHook / on 机制。
    每个钩子名称可注册多个处理器，按 priority 顺序调用。

    用法示例：
        hooks = HookRegistry()

        # 注册：在每次 Agent 结束时打印日志
        @hooks.on("agent_end")
        async def log_end(ctx: HookContext, **kwargs):
            print(f"Agent {ctx.agent_name} finished in session {ctx.session_id}")

        # 注册：在构建 prompt 前注入额外信息
        @hooks.on("before_prompt_build", priority=-10)
        def inject_context(ctx: HookContext, **kwargs) -> str:
            return "Today is Monday. Be helpful."  # 返回值注入到 system_prompt

        # 触发
        await hooks.emit("agent_end", session_id="s1", agent_name="assistant")
    """

    def __init__(self) -> None:
        # key: hook_name, value: sorted list of HookHandler
        self._handlers: dict[str, list[HookHandler]] = defaultdict(list)

    # ==================== 注册 ====================

    def on(
        self,
        hook_name: str,
        handler: Optional[Callable] = None,
        *,
        priority: int = 0,
        plugin_id: str = "",
    ) -> Callable:
        """
        注册钩子处理器。可作为装饰器或直接调用。

        Args:
            hook_name: 钩子名称（必须在 HOOK_NAMES 中）
            handler:   处理函数（可同步或异步）
            priority:  优先级，越小越先执行（默认 0）
            plugin_id: 来源插件标识（用于调试）

        Returns:
            handler（原函数，支持 @hooks.on("xxx") 装饰器用法）

        Raises:
            ValueError: hook_name 不合法时
        """
        if hook_name not in HOOK_NAMES:
            raise ValueError(
                f"Unknown hook: '{hook_name}'. "
                f"Available hooks: {sorted(HOOK_NAMES)}"
            )

        def _register(fn: Callable) -> Callable:
            entry = HookHandler(handler=fn, priority=priority, plugin_id=plugin_id)
            self._handlers[hook_name].append(entry)
            # 按 priority 重新排序
            self._handlers[hook_name].sort(key=lambda h: h.priority)
            logger.debug(
                f"[HookRegistry] Registered '{hook_name}' handler '{fn.__name__}' "
                f"(priority={priority}, plugin={plugin_id or 'core'})"
            )
            return fn

        if handler is not None:
            return _register(handler)
        return _register

    def register(
        self,
        hook_name: str,
        handler: Callable,
        priority: int = 0,
        plugin_id: str = "",
    ) -> None:
        """register 是 on 的别名，用于非装饰器场景"""
        self.on(hook_name, handler, priority=priority, plugin_id=plugin_id)

    # ==================== 触发 ====================

    async def emit(
        self,
        hook_name: str,
        session_id: Optional[str] = None,
        agent_name: Optional[str] = None,
        **kwargs: Any,
    ) -> list[Any]:
        """
        异步触发钩子，收集所有处理器的非 None 返回值。

        对应 OpenClaw 的 hook 触发机制。
        如果 before_* 钩子的处理器返回非 None，调用方可以选择中断后续流程。

        Args:
            hook_name:  钩子名称
            session_id: 当前 session ID（用于上下文）
            agent_name: 当前 agent 名称（用于上下文）
            **kwargs:   传给处理器的额外数据

        Returns:
            所有处理器的非 None 返回值列表（顺序与处理器优先级一致）
        """
        handlers = self._handlers.get(hook_name, [])
        if not handlers:
            return []

        ctx = HookContext(
            hook_name=hook_name,
            session_id=session_id,
            agent_name=agent_name,
            data=kwargs,
        )

        results: list[Any] = []
        for entry in handlers:
            try:
                result = entry.handler(ctx, **kwargs)
                if inspect.isawaitable(result):
                    result = await result
                if result is not None:
                    results.append(result)
            except Exception as e:
                logger.error(
                    f"[HookRegistry] Hook '{hook_name}' handler "
                    f"'{entry.handler.__name__}' raised: {e}",
                    exc_info=True,
                )
                # 错误隔离：单个处理器异常不影响其他处理器
        return results

    def emit_sync(
        self,
        hook_name: str,
        session_id: Optional[str] = None,
        agent_name: Optional[str] = None,
        **kwargs: Any,
    ) -> list[Any]:
        """
        同步触发钩子（仅在无法使用 await 的上下文中使用）。
        注意：异步处理器在此模式下会被跳过（仅调用同步处理器）。
        """
        handlers = self._handlers.get(hook_name, [])
        if not handlers:
            return []

        ctx = HookContext(
            hook_name=hook_name,
            session_id=session_id,
            agent_name=agent_name,
            data=kwargs,
        )

        results: list[Any] = []
        for entry in handlers:
            if inspect.iscoroutinefunction(entry.handler):
                logger.warning(
                    f"[HookRegistry] Skipping async handler '{entry.handler.__name__}' "
                    f"in sync emit of '{hook_name}'"
                )
                continue
            try:
                result = entry.handler(ctx, **kwargs)
                if result is not None:
                    results.append(result)
            except Exception as e:
                logger.error(
                    f"[HookRegistry] Hook '{hook_name}' sync handler "
                    f"'{entry.handler.__name__}' raised: {e}",
                    exc_info=True,
                )
        return results

    # ==================== 查询 ====================

    def list_handlers(self, hook_name: str) -> list[str]:
        """返回指定钩子下所有处理器的名称列表（用于调试）"""
        return [h.handler.__name__ for h in self._handlers.get(hook_name, [])]

    def handler_count(self, hook_name: str) -> int:
        """返回指定钩子下处理器数量"""
        return len(self._handlers.get(hook_name, []))

    def __repr__(self) -> str:
        active = {k: len(v) for k, v in self._handlers.items() if v}
        return f"HookRegistry(active_hooks={active})"
