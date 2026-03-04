"""
tiny_adk - 简化版 Agent Development Kit

核心组件:
- Agent: 定义 AI agent 的蓝图（Pydantic BaseModel）
- SequentialAgent: 顺序执行多个子 Agent
- LoopAgent: 循环执行子 Agent
- Runner: 无状态执行引擎（绑定 Agent）
- Tool/BaseTool: 可调用的工具函数
- Session: 会话状态管理
- SessionService: Session 持久化服务
- InvocationContext: 单次调用上下文
- Event: 事件系统
- Config: 配置管理

多 Agent 支持:
- sub_agents: 子 Agent 列表
- parent_agent: 父 Agent（自动设置）
- transfer_to_agent: 内置工具，用于 Agent 跳转
- SequentialAgent: 顺序执行多个 Agent
- LoopAgent: 循环执行直到 escalate

架构:
- Runner: 执行编排（绑定 Agent）
- Flow: Reason-Act 循环 + 工具执行
- Model: LLM 抽象 + 请求/响应格式化

Web 服务:
- 请使用独立的 web 模块: from web import AgentService
"""

from .agents import Agent, BaseAgent, LlmAgent, SequentialAgent, LoopAgent
from .config import Config, LLMConfig, RunnerConfig, get_config, set_config
from .events import Event, EventType, EventActions, create_transfer_event, create_escalate_event
from .runner import Runner
from .session import Session, SessionService, SQLiteSessionService, InvocationContext
from .tools import Tool, BaseTool, tool, TransferToAgentTool, EscalateTool, create_transfer_tool, create_escalate_tool

# Flow 层
from .flows import BaseFlow, SimpleFlow

# Model 层
from .models import BaseLlm, LlmRequest, LlmResponse, OpenAILlm
from .models import FunctionCall, ToolCall

# Memory 层
from .memory import (
    MemoryEntry,
    BaseMemoryService,
    SearchResult,
    InMemoryService,
    VectorMemoryService,
    MemoryManager,
    # 基础 Memory 工具
    MemoryToolContext,
    PreloadMemoryTool,
    LoadMemoryTool,
    preload_memory_tool,
    load_memory_tool,
    # 智能记忆（推荐）
    SmartMemoryConfig,
    SmartPreloadMemoryTool,
    EntityExtractor,
    MemorySummarizer,
    smart_preload_memory_tool,
    compact_smart_memory_tool,
    detailed_smart_memory_tool,
)
from .memory.memory_entry import MemoryType

__all__ = [
    # 核心组件
    'Agent',
    'BaseAgent',
    'LlmAgent',
    'SequentialAgent',
    'LoopAgent',
    'Config',
    'LLMConfig',
    'RunnerConfig',
    'Event',
    'EventType',
    'EventActions',
    'Runner',
    'Session',
    'SessionService',
    'SQLiteSessionService',
    'InvocationContext',
    'Tool',
    'BaseTool',
    'tool',
    'get_config',
    'set_config',
    
    # 多 Agent 工具
    'TransferToAgentTool',
    'EscalateTool',
    'create_transfer_tool',
    'create_escalate_tool',
    'create_transfer_event',
    'create_escalate_event',
    
    # Flow 层
    'BaseFlow',
    'SimpleFlow',
    
    # Model 层
    'BaseLlm',
    'LlmRequest',
    'LlmResponse',
    'OpenAILlm',
    'FunctionCall',
    'ToolCall',
    
    # Memory 层
    'MemoryEntry',
    'MemoryType',
    'BaseMemoryService',
    'SearchResult',
    'InMemoryService',
    'VectorMemoryService',
    'MemoryManager',
    # 基础 Memory 工具
    'MemoryToolContext',
    'PreloadMemoryTool',
    'LoadMemoryTool',
    'preload_memory_tool',
    'load_memory_tool',
    # 智能记忆（推荐）
    'SmartMemoryConfig',
    'SmartPreloadMemoryTool',
    'EntityExtractor',
    'MemorySummarizer',
    'smart_preload_memory_tool',
    'compact_smart_memory_tool',
    'detailed_smart_memory_tool',
]

__version__ = '0.7.0'  # 智能记忆系统
