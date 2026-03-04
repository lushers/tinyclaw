"""
claw/plugins/types.py - 插件 API 接口定义

对应 OpenClaw src/plugins/types.ts OpenClawPluginApi。
插件通过 PluginApi 注册工具、钩子、渠道等能力，不直接依赖内部实现。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Callable, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from claw.hooks.registry import HookRegistry
    from tiny_adk import BaseTool


class PluginApi:
    """
    插件注册接口，传入 plugin.register(api) 中。
    提供注册工具、钩子的方法。

    对应 OpenClaw OpenClawPluginApi。
    """

    def __init__(
        self,
        plugin_id: str,
        hooks: "HookRegistry",
        tool_collector: list["BaseTool"],
    ) -> None:
        self._id = plugin_id
        self._hooks = hooks
        self._tools = tool_collector

    @property
    def id(self) -> str:
        return self._id

    def register_tool(self, tool: "BaseTool") -> None:
        """注册一个工具（运行时提供给 Agent 使用）。"""
        self._tools.append(tool)

    def on(
        self,
        hook_name: str,
        handler: Callable,
        priority: int = 0,
    ) -> None:
        """注册生命周期钩子处理器。"""
        self._hooks.on(hook_name, handler, priority=priority, plugin_id=self._id)

    # on 的别名，保持与 OpenClaw register_hook 一致
    def register_hook(self, hook_name: str, handler: Callable, priority: int = 0) -> None:
        self.on(hook_name, handler, priority=priority)


class PluginSpec(ABC):
    """
    插件规范基类。所有插件继承此类并实现 register。

    对应 OpenClaw 插件格式：
        const myPlugin = {
            id: "my-plugin",
            register(api) { api.registerTool(...); api.on(...) }
        }

    示例：
        class MyPlugin(PluginSpec):
            id = "my-plugin"
            name = "My Plugin"

            def register(self, api: PluginApi) -> None:
                api.register_tool(my_tool)
                api.on("agent_end", lambda ctx, **kw: print("done"))
    """

    id: str = ""
    name: str = ""
    description: str = ""

    @abstractmethod
    def register(self, api: PluginApi) -> None:
        """插件注册入口，在此处调用 api.register_tool / api.on 等。"""
