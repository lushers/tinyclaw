"""
claw/plugins/registry.py - 插件注册表

对应 OpenClaw src/plugins/registry.ts。
管理插件的加载、工具收集，与 HookRegistry 和 ClawRunner 协同。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from .types import PluginApi, PluginSpec

if TYPE_CHECKING:
    from tiny_adk import BaseTool
    from claw.hooks.registry import HookRegistry

logger = logging.getLogger(__name__)


class PluginRegistry:
    """
    插件注册表：加载插件并汇总其注册的工具和钩子。

    用法：
        registry = PluginRegistry(hooks)
        registry.load(MemoryCorePlugin())
        registry.load(WeatherPlugin())

        # 获取所有插件贡献的工具（传给 Agent）
        extra_tools = registry.get_tools()

        # 钩子已自动注册到 hooks，runner 直接使用即可
    """

    def __init__(self, hooks: "HookRegistry") -> None:
        self._hooks = hooks
        self._plugins: dict[str, PluginSpec] = {}
        self._tools: list["BaseTool"] = []

    def load(self, plugin: PluginSpec) -> None:
        """加载并注册一个插件。"""
        if not plugin.id:
            raise ValueError(f"Plugin {type(plugin).__name__} must have a non-empty id")
        if plugin.id in self._plugins:
            logger.warning(f"[PluginRegistry] Plugin '{plugin.id}' already loaded, skipping")
            return

        # 创建该插件独立的工具收集列表
        plugin_tools: list["BaseTool"] = []
        api = PluginApi(
            plugin_id=plugin.id,
            hooks=self._hooks,
            tool_collector=plugin_tools,
        )

        try:
            plugin.register(api)
        except Exception as e:
            logger.error(f"[PluginRegistry] Plugin '{plugin.id}' register() failed: {e}", exc_info=True)
            raise

        self._plugins[plugin.id] = plugin
        self._tools.extend(plugin_tools)

        logger.info(
            f"[PluginRegistry] Loaded plugin '{plugin.id}' "
            f"({len(plugin_tools)} tools, name={plugin.name!r})"
        )

    def get_tools(self) -> list["BaseTool"]:
        """返回所有插件注册的工具列表（拷贝）。"""
        return list(self._tools)

    def loaded_ids(self) -> list[str]:
        return list(self._plugins.keys())

    def __repr__(self) -> str:
        return f"PluginRegistry(plugins={self.loaded_ids()}, tools={len(self._tools)})"
