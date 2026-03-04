# Claw vs Tiny-Agent-Frame 代码重复分析与重构计划

## 一、问题概述

经过详细代码分析，发现 `claw/core/` 目录与 `tiny-agent-frame/tiny_adk/` 存在**高度代码重复**：

| 模块 | tiny-agent-frame | claw | 重复程度 |
|------|-----------------|------|---------|
| Agent 基类 | `tiny_adk/agents/base_agent.py` | `claw/core/agents/base_agent.py` | **~95%** |
| LLM Agent | `tiny_adk/agents/llm_agent.py` | `claw/core/agents/llm_agent.py` | **~90%** |
| SequentialAgent | `tiny_adk/agents/sequential_agent.py` | `claw/core/agents/sequential_agent.py` | **~95%** |
| LoopAgent | `tiny_adk/agents/loop_agent.py` | `claw/core/agents/loop_agent.py` | **~95%** |
| BaseFlow | `tiny_adk/flows/base_flow.py` | `claw/core/flows/base_flow.py` | **~90%** |
| SimpleFlow | `tiny_adk/flows/simple_flow.py` | `claw/core/flows/simple_flow.py` | **~85%** |
| Memory 系统 | `tiny_adk/memory/` | `claw/core/memory/` | **~90%** |
| Model 抽象 | `tiny_adk/models/` | `claw/core/models/` | **~85%** |
| Tools | `tiny_adk/tools.py` | `claw/core/tools.py` | **~90%** |
| Events | `tiny_adk/events.py` | `claw/core/events.py` | **~95%** |
| Session | `tiny_adk/session.py` | `claw/core/session.py` | **~90%** |
| Config | `tiny_adk/config.py` | `claw/core/config.py` | **~85%** |

**统计**：约 **~3,500+ 行代码重复**

---

## 二、架构对比

### 相同的核心架构（完全重复）

```
┌────────────────────────────────────────┐
│  Runner: 会话管理 + 执行编排             │
├────────────────────────────────────────┤
│  Flow: Reason-Act 循环 + 工具执行        │
├────────────────────────────────────────┤
│  Model: LLM 抽象 + 请求/响应格式化       │
├────────────────────────────────────────┤
│  Memory: 短期/长期/向量存储              │
├────────────────────────────────────────┤
│  Agent: Base/Llm/Sequential/Loop         │
└────────────────────────────────────────┘
```

### Claw 特有的功能（应该保留）

| 模块 | 功能描述 | 状态 |
|------|---------|------|
| `claw/runner/` | ClawRunner（增强版，带重试、Session Lane） | **保留并增强** |
| `claw/channels/` | Telegram/Discord 适配器 | **保留** |
| `claw/gateway/` | WebSocket 网关 | **保留** |
| `claw/routing/` | 消息路由 | **保留** |
| `claw/auth/` | 多 API Key 轮换 | **保留** |
| `claw/compaction/` | 上下文自动压缩 | **保留** |
| `claw/tool_policy/` | 工具策略管道 | **保留** |
| `claw/plugins/` | 插件系统 | **保留** |
| `claw/tools/builtin/` | Bash/File/Web 工具 | **保留** |
| `claw/hooks/` | 生命周期钩子 | **保留** |
| `claw/subagent/` | 子 Agent 管理 | **保留** |
| `claw/cli/` | 命令行接口 | **保留** |
| `claw/auto_reply/` | 入站消息分发 | **保留** |

---

## 三、重构方案

### 方案一：推荐 - 完全复用 tiny-agent-frame（优雅方式）

```
tinyclaw/
├── tiny-agent-frame/          # 作为整体依赖（Git Submodule 或 pip install）
│   └── tiny_adk/             # 核心框架
├── claw/                     # Claw 特有功能
│   ├── __init__.py           # 从 tiny_adk re-export + claw 特有功能
│   ├── runner/               # ClawRunner（继承并增强 tiny_adk.Runner）
│   ├── channels/             # 渠道适配器
│   ├── gateway/              # WebSocket 网关
│   ├── routing/              # 消息路由
│   ├── auth/                 # 认证管理
│   ├── compaction/           # 上下文压缩
│   ├── tool_policy/          # 工具策略
│   ├── plugins/              # 插件系统
│   ├── tools/builtin/        # 内置工具
│   ├── hooks/                # 钩子系统
│   ├── subagent/             # 子 Agent 管理
│   ├── auto_reply/           # 入站分发
│   └── cli/                  # 命令行
└── examples/                 # 示例项目
```

**具体改动：**

1. **删除 `claw/core/` 目录**（~3,500 行重复代码）
2. **修改 `claw/__init__.py`**：
   - 从 `tiny_adk` 导入所有核心组件
   - 导出 Claw 特有功能
3. **修改 `claw/runner/runner.py`**：
   - 让 `ClawRunner` 继承 `tiny_adk.Runner`
   - 添加增强功能（钩子、重试、Session Lane 等）

### 代码示例

#### 修改后的 `claw/__init__.py`：

```python
"""
Claw - Production-grade Multi-Agent Framework
Built on top of tiny-agent-frame
"""

# ============================================================
# 从 tiny-agent-frame 导入所有核心组件（完全复用）
# ============================================================
from tiny_adk import (
    # Agent 系统
    BaseAgent, LlmAgent, SequentialAgent, LoopAgent,
    # Flow 系统
    BaseFlow, SimpleFlow,
    # Model 系统
    BaseLlm, OpenAILlm, LlmRequest, LlmResponse,
    # Memory 系统
    MemoryEntry, MemoryManager, BaseMemoryService,
    VectorMemoryService, InMemoryService,
    SmartPreloadMemoryTool, smart_preload_memory_tool,
    # 工具系统
    BaseTool, Tool, tool,
    TransferToAgentTool, EscalateTool,
    # 事件系统
    Event, EventType, Session,
    # 执行引擎
    Runner,
    # 配置
    Config, get_config, set_config,
)

# ============================================================
# Claw 特有功能（生产级增强）
# ============================================================
from .runner.runner import ClawRunner
from .channels.base import ChannelAdapter
from .channels.telegram.adapter import TelegramAdapter
from .channels.discord.adapter import DiscordAdapter
from .auth.profile import AuthProfileStore
from .compaction.compactor import SessionCompactor
from .tool_policy.policy import ToolPolicy
from .plugins.registry import PluginRegistry
from .hooks.registry import HookRegistry
from .subagent.registry import SubagentRegistry
from .routing.resolve_route import Router
from .auto_reply.dispatch import InboundDispatcher
from .gateway.server import WebSocketGateway

__version__ = "0.1.0"

__all__ = [
    # tiny_adk 核心组件
    "BaseAgent", "LlmAgent", "SequentialAgent", "LoopAgent",
    "BaseFlow", "SimpleFlow",
    "BaseLlm", "OpenAILlm", "LlmRequest", "LlmResponse",
    "MemoryEntry", "MemoryManager", "BaseMemoryService",
    "VectorMemoryService", "InMemoryService",
    "SmartPreloadMemoryTool", "smart_preload_memory_tool",
    "BaseTool", "Tool", "tool",
    "TransferToAgentTool", "EscalateTool",
    "Event", "EventType", "Session",
    "Runner",  # 基础 Runner
    "Config", "get_config", "set_config",
    # Claw 增强组件
    "ClawRunner",  # 增强版 Runner（推荐生产环境使用）
    "ChannelAdapter", "TelegramAdapter", "DiscordAdapter",
    "AuthProfileStore", "SessionCompactor", "ToolPolicy",
    "PluginRegistry", "HookRegistry", "SubagentRegistry",
    "Router", "InboundDispatcher", "WebSocketGateway",
]
```

#### 修改后的 `claw/runner/runner.py`：

```python
"""
ClawRunner - 增强版 Runner
继承自 tiny_adk.Runner，添加生产级功能
"""
from tiny_adk import Runner, Agent, Session
from typing import Optional

from ..hooks.registry import HookRegistry
from ..auth.profile import AuthProfileStore
from ..compaction.compactor import SessionCompactor
from ..tool_policy.policy import ToolPolicy
from ..plugins.registry import PluginRegistry


class ClawRunner(Runner):
    """
    Claw 增强版 Runner，在 tiny_adk.Runner 基础上添加：
    - Session Lane 并发控制
    - 自动重试机制
    - 钩子系统
    - 认证轮换
    - 上下文压缩
    - 工具策略
    - 插件支持
    """

    def __init__(
        self,
        agent: Agent,
        hook_registry: Optional[HookRegistry] = None,
        auth_store: Optional[AuthProfileStore] = None,
        compactor: Optional[SessionCompactor] = None,
        tool_policy: Optional[ToolPolicy] = None,
        plugin_registry: Optional[PluginRegistry] = None,
        **kwargs
    ):
        super().__init__(agent, **kwargs)
        self.hook_registry = hook_registry
        self.auth_store = auth_store
        self.compactor = compactor
        self.tool_policy = tool_policy
        self.plugin_registry = plugin_registry
        # ... 其他初始化

    async def run_async(self, session: Session, **kwargs):
        """增强版执行，添加重试、钩子、压缩等功能"""
        # 1. 执行前钩子
        if self.hook_registry:
            await self.hook_registry.execute("before_run", session)

        # 2. 上下文压缩（如果需要）
        if self.compactor:
            await self.compactor.compact_if_needed(session)

        # 3. 调用父类（tiny_adk.Runner）的执行
        result = await super().run_async(session, **kwargs)

        # 4. 执行后钩子
        if self.hook_registry:
            await self.hook_registry.execute("after_run", session, result)

        return result
```

---

## 四、重构步骤

### Phase 1: 准备工作
1. 确保 `tiny-agent-frame` 可以通过 pip 安装
2. 创建临时分支进行重构

### Phase 2: 删除重复代码
```bash
# 删除 core 目录
rm -rf claw/core/

# 删除 __pycache__
find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
```

### Phase 3: 修改入口文件
修改 `claw/__init__.py` 从 `tiny_adk` 导入

### Phase 4: 修改 Runner
让 `ClawRunner` 继承 `tiny_adk.Runner`

### Phase 5: 测试验证
- 确保所有示例项目能正常运行
- 确保 Claw 特有功能正常

---

## 五、收益分析

### 代码量减少
- 删除 ~3,500 行重复代码
- 维护成本降低 50%+

### 架构更清晰
```
tiny_adk: 核心框架（通用功能）
    ↓ 依赖
claw: 生产增强（特有功能）
```

### 维护优势
1. **单一职责**：`tiny_adk` 负责核心，`claw` 负责生产增强
2. **版本管理**：可以独立升级 `tiny_adk` 而不影响 `claw`
3. **测试简化**：核心逻辑只需在 `tiny_adk` 测试一次
4. **文档清晰**：用户知道哪些是核心功能，哪些是 Claw 特有

### 使用方式

```python
# 基础使用（tiny_adk 功能）
from claw import LlmAgent, Runner, MemoryManager

# 高级使用（Claw 增强功能）
from claw import ClawRunner, TelegramAdapter, HookRegistry

# 创建基础 Agent（来自 tiny_adk）
agent = LlmAgent(
    name="assistant",
    instruction="You are a helpful assistant",
    model="gpt-4"
)

# 使用增强 Runner（Claw 特有）
runner = ClawRunner(
    agent=agent,
    hook_registry=HookRegistry(),
    auth_store=AuthProfileStore()
)
```

---

## 六、风险与缓解

| 风险 | 缓解措施 |
|------|---------|
| tiny_adk API 变化 | 锁定版本或添加兼容性测试 |
| 功能差异 | 仔细对比确保行为一致 |
| 示例项目失效 | 全面测试所有 examples |

---

## 七、结论

**强烈建议采用方案一**：完全复用 `tiny-agent-frame`，删除 `claw/core/` 重复代码。

这样可以让 `tiny-agent-frame` 作为**独立、可复用**的核心框架，而 `claw` 专注于**生产级增强功能**，形成清晰的分层架构。
