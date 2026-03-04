"""
Memory 模块 - 为 Agent 提供记忆能力

设计理念（融合 ADK 和 CrewAI 的优点）：
- 简洁的 API 设计（参考 ADK）
- 分层记忆类型（参考 CrewAI，但更精简）
- 与 Session/Event 系统深度集成

记忆类型：
- ShortTermMemory: 会话级记忆（当前对话上下文）
- LongTermMemory: 用户级记忆（跨会话持久化）

存储后端：
- InMemoryStorage: 内存存储（开发/测试）
- VectorStorage: 向量存储（语义搜索）
- SQLiteStorage: SQLite存储（持久化）

Memory 工具：
- smart_preload_memory_tool: 智能预加载（推荐！分层融合，自动摘要）
- preload_memory_tool: 基础预加载
- load_memory_tool: 模型主动调用
"""

from .memory_entry import MemoryEntry, MemoryType
from .base_memory_service import BaseMemoryService, SearchResult
from .in_memory_service import InMemoryService
from .vector_memory_service import VectorMemoryService
from .memory_manager import MemoryManager
from .memory_tools import (
    MemoryToolContext,
    PreloadMemoryTool,
    LoadMemoryTool,
    preload_memory_tool,
    load_memory_tool,
)
from .smart_memory import (
    SmartMemoryConfig,
    SmartPreloadMemoryTool,
    EntityExtractor,
    MemorySummarizer,
    smart_preload_memory_tool,
    compact_smart_memory_tool,
    detailed_smart_memory_tool,
)
from .llm_memory_extractor import (
    LLMMemoryConfig,
    LLMMemoryExtractor,
    llm_memory_extractor,
)
from .user_profile_manager import (
    UserProfileConfig,
    UserProfileManager,
    user_profile_manager,
)

__all__ = [
    # 数据结构
    'MemoryEntry',
    'MemoryType',
    'SearchResult',
    # 服务
    'BaseMemoryService',
    'InMemoryService',
    'VectorMemoryService',
    'MemoryManager',
    # 基础工具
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
    # LLM 记忆提取
    'LLMMemoryConfig',
    'LLMMemoryExtractor',
    'llm_memory_extractor',
    # 用户画像管理
    'UserProfileConfig',
    'UserProfileManager',
    'user_profile_manager',
]

