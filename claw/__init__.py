"""
python-claw v0.1.0 - OpenClaw 的 Python 实现

基于 tiny_adk(@lushers/tiny-agent-frame) 构建的测试级多 Agent 框架。

架构：
    tiny_adk         核心原语（Agent / Tool / Session / Event / Flow / Memory）
    claw.hooks       生命周期钩子                  Phase 1
    claw.runner      ClawRunner（Session Lane + 重试）Phase 1
    claw.auth        多 Auth Profile 轮换           Phase 2
    claw.compaction  上下文自动压缩                  Phase 2
    claw.tool_policy 工具策略管道                   Phase 2
    claw.plugins     插件系统                       Phase 2
    claw.channels    渠道抽象（Telegram / Discord）  Phase 3
    claw.routing     消息路由                       Phase 4
    claw.auto_reply  入站消息分发                   Phase 4
    claw.gateway     WebSocket 网关                 Phase 4
    claw.cli         CLI 接口                       Phase 5
"""

__version__ = "0.1.0"

# 确保项目根目录在 Python 路径中（claw 与 tiny_adk 为同级包）
import os
import sys
_claw_dir = os.path.dirname(os.path.abspath(__file__))
_project_root = os.path.dirname(_claw_dir)
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

# ============================================================
# 从 tiny_adk 导入所有核心组件
# ============================================================
from tiny_adk import (
    # Agent 系统
    BaseAgent, LlmAgent, Agent, SequentialAgent, LoopAgent,
    # Model 系统
    BaseLlm, LlmRequest, LlmResponse, OpenAILlm,
    # Flow 系统
    BaseFlow, SimpleFlow,
    # Session 系统
    Session, SessionService, SQLiteSessionService, InvocationContext,
    # 事件系统
    Event, EventType, EventActions,
    # 工具系统
    BaseTool, Tool, tool,
    TransferToAgentTool, EscalateTool, create_transfer_tool, create_escalate_tool,
    create_transfer_event, create_escalate_event,
    # 配置
    Config, get_config, set_config,
    # Memory 系统
    MemoryEntry, MemoryType, SearchResult,
    BaseMemoryService, InMemoryService, VectorMemoryService, MemoryManager,
    MemoryToolContext, PreloadMemoryTool, LoadMemoryTool, preload_memory_tool, load_memory_tool,
    SmartMemoryConfig, SmartPreloadMemoryTool, EntityExtractor, MemorySummarizer,
    smart_preload_memory_tool, compact_smart_memory_tool, detailed_smart_memory_tool,
    # 执行引擎
    Runner,
)

# ============================================================
# Claw 特有功能（生产级增强）
# ============================================================

# ── Phase 1 ───────────────────────────────────────────────────────
from claw.hooks import HookRegistry, HookContext, HOOK_NAMES
from claw.runner import ClawRunner

# ── Phase 2 ───────────────────────────────────────────────────────
from claw.auth import AuthProfile, AuthProfileStore
from claw.compaction import SessionCompactor
from claw.tool_policy import ToolPolicy, apply_policy, apply_policy_pipeline
from claw.plugins import PluginApi, PluginSpec, PluginRegistry

# ── Phase 3 ───────────────────────────────────────────────────────
from claw.channels import (
    ChannelPlugin, ChannelCapabilities, ChannelStatus,
    InboundMessage, OutboundMessage,
    MessageBus, ChannelManager,
)

# ── Phase 4 ───────────────────────────────────────────────────────
from claw.routing import SessionKey, Router, RouteRule
from claw.auto_reply import Dispatcher
from claw.gateway import Gateway

# ── Subagent & Built-in Tools ─────────────────────────────────────
from claw.subagent import SubagentRegistry, SpawnAgentTool
from claw.tools.builtin import (
    read_file, write_file, edit_file, list_files,
    bash,
    web_search, web_fetch,
)

__all__ = [
    # tiny_adk 核心组件
    "BaseAgent", "LlmAgent", "Agent", "SequentialAgent", "LoopAgent",
    "BaseLlm", "LlmRequest", "LlmResponse", "OpenAILlm",
    "BaseFlow", "SimpleFlow",
    "Session", "SessionService", "SQLiteSessionService", "InvocationContext",
    "Event", "EventType", "EventActions",
    "BaseTool", "Tool", "tool",
    "TransferToAgentTool", "EscalateTool", "create_transfer_tool", "create_escalate_tool",
    "create_transfer_event", "create_escalate_event",
    "Config", "get_config", "set_config",
    # tiny_adk Memory 组件
    "MemoryEntry", "MemoryType", "SearchResult",
    "BaseMemoryService", "InMemoryService", "VectorMemoryService", "MemoryManager",
    "MemoryToolContext", "PreloadMemoryTool", "LoadMemoryTool", "preload_memory_tool", "load_memory_tool",
    "SmartMemoryConfig", "SmartPreloadMemoryTool", "EntityExtractor", "MemorySummarizer",
    "smart_preload_memory_tool", "compact_smart_memory_tool", "detailed_smart_memory_tool",
    # tiny_adk Runner（基础版）
    "Runner",
    # Claw Phase 1
    "HookRegistry", "HookContext", "HOOK_NAMES",
    "ClawRunner",  # 增强版 Runner（推荐生产环境使用）
    # Claw Phase 2
    "AuthProfile", "AuthProfileStore",
    "SessionCompactor",
    "ToolPolicy", "apply_policy", "apply_policy_pipeline",
    "PluginApi", "PluginSpec", "PluginRegistry",
    # Claw Phase 3
    "ChannelPlugin", "ChannelCapabilities", "ChannelStatus",
    "InboundMessage", "OutboundMessage",
    "MessageBus", "ChannelManager",
    # Claw Phase 4
    "SessionKey", "Router", "RouteRule",
    "Dispatcher",
    "Gateway",
    # Claw Subagent
    "SubagentRegistry", "SpawnAgentTool",
    # Claw Built-in tools
    "read_file", "write_file", "edit_file", "list_files",
    "bash",
    "web_search", "web_fetch",
]
