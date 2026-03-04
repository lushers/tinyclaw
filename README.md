# python-claw

OpenClaw 的 Python 实现

基于 `tiny_adk` 扩展，提供从单机 Agent 对话到多渠道（Discord / Telegram）接入的完整工具链

参考: 

- [OpenClaw](https://github.com/openclaw/openclaw)
- [nanobot](https://github.com/HKUDS/nanobot.git)

---

## 目录

- [5 分钟快速上手](#5-分钟快速上手)
- [Discord Bot](#discord-bot)
- [核心概念](#核心概念)
- [内置工具集](#内置工具集)
- [子代理模式](#子代理模式)
- [Hook 生命周期](#hook-生命周期)
- [配置方式](#配置方式)
- [模块架构](#模块架构)
- [当前状态](#当前状态)

---

## 5 分钟快速上手

### 安装

```bash
pip install -r requirements.txt 
```

### 配置 LLM

创建 `tiny_adk.yaml`（项目根目录）：

```yaml
llm:
  api_base: https://api.openai.com/v1
  api_key: sk-xxxxxxxx
  model: gpt-4o-mini
```

或使用环境变量：

```bash
export TINY_ADK_API_BASE=https://api.openai.com/v1
export TINY_ADK_API_KEY=sk-xxxxxxxx
export TINY_ADK_MODEL=gpt-4o-mini
```

> 兼容任何 OpenAI 格式接口：Ollama、vLLM、Moonshot、MiniMax、Kimi 等。

### 运行
* python -m claw agent
* python -m claw gateway
* python -m claw --help 获取更多信息
---

## 核心概念

### Agent

```python
from claw import LlmAgent, SequentialAgent, LoopAgent

# 单 LLM Agent
agent = LlmAgent(
    name="assistant",          # 必须是合法 Python 标识符
    instruction="你是助手",     # 系统提示词
    model=llm,                 # LLM 实例或模型名称字符串
    tools=[web_search, bash],  # 工具列表
    max_iterations=8,          # Reason-Act 最大循环次数
    max_tokens=1000,
)

# 顺序流水线（不调用 LLM，编排子 Agent）
pipeline = SequentialAgent(
    name="pipeline",
    sub_agents=[analyzer, writer, reviewer],
)

# 循环执行（直到子 Agent escalate 退出）
refiner = LoopAgent(
    name="refiner",
    max_iterations=3,
    sub_agents=[writer, critic],
)
```

### Tool（工具）

```python
from claw import tool

# 方式 1：装饰器（推荐，最简洁）
@tool(description="搜索天气信息")
def get_weather(city: str) -> str:
    """
    Args:
        city: 城市名称，如 '北京'
    """
    return f"{city}: 晴，25°C"

# 方式 2：继承 BaseTool（适合复杂工具）
from claw import BaseTool

class MyTool(BaseTool):
    name: str = "my_tool"
    description: str = "自定义工具"

    async def run_async(self, args: dict, context=None) -> str:
        return f"处理: {args}"

    def to_function_declaration(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "input": {"type": "string", "description": "输入内容"},
                },
                "required": ["input"],
            },
        }
```

### Session（会话）

```python
from claw import SessionService, SQLiteSessionService

# 内存会话（重启后消失）
svc = SessionService()

# SQLite 持久化（推荐生产使用）
svc = SQLiteSessionService("sessions.db")
```

### ClawRunner

```python
from claw import ClawRunner, HookRegistry, AuthProfile, AuthProfileStore

runner = ClawRunner(
    app_name="myapp",
    agent=agent,
    session_service=svc,
    hooks=hooks,                    # 可选：生命周期钩子
    auth_profiles=AuthProfileStore([ # 可选：多 API Key 轮换
        AuthProfile(api_key="key-1", api_base="https://..."),
        AuthProfile(api_key="key-2", api_base="https://..."),
    ]),
)
```

---

## 内置工具集

```python
from claw import read_file, write_file, edit_file, list_files, bash, web_search, web_fetch
```

| 工具 | 说明 | 关键参数 |
|------|------|---------|
| `read_file` | 读取文件内容（支持行范围） | `path`, `start_line`, `end_line` |
| `write_file` | 写入/创建文件 | `path`, `content` |
| `edit_file` | 精确字符串替换（唯一匹配保护） | `path`, `old_string`, `new_string` |
| `list_files` | 列目录（支持 glob + 递归） | `path`, `pattern`, `recursive` |
| `bash` | 执行 Shell 命令（30s 超时，危险命令黑名单） | `command`, `timeout` |
| `web_search` | 搜索网页（DuckDuckGo 免 Key；设 `TAVILY_API_KEY` 升级） | `query`, `max_results` |
| `web_fetch` | 抓取 URL 内容，自动剥离 HTML | `url`, `max_chars` |

> 文件工具的工作区根目录由 `CLAW_WORKSPACE` 环境变量控制（默认 cwd），有路径穿越保护。

---

## 子代理模式

```python
from claw import LlmAgent, SubagentRegistry, SessionService

svc = SessionService()

# 专家子代理
math_agent = LlmAgent(name="math_expert", description="数学计算专家", instruction="...", model=llm)
writer_agent = LlmAgent(name="writer", description="写作创意专家", instruction="...", model=llm)

# 注册表
registry = SubagentRegistry(svc)
registry.register(math_agent, writer_agent)
spawn_tool = registry.make_spawn_tool()

# 宿主 Agent 获得 spawn_agent 工具
host = LlmAgent(
    name="coordinator",
    instruction="遇到数学问题委托给 math_expert，写作问题委托给 writer。",
    model=llm,
    tools=[spawn_tool],
)
```

**特性**：
- 每次孵化创建独立子会话（上下文隔离）
- 嵌套深度限制（默认 3 层），防止无限递归
- 子代理的结果以字符串形式返回给宿主 Agent

---

## Hook 生命周期

```python
from claw import HookRegistry, HookContext, ClawRunner

hooks = HookRegistry()

@hooks.on("before_agent_start")
async def on_start(ctx: HookContext, **kw):
    print(f"Agent 开始 session={ctx.session_id}")

@hooks.on("before_prompt_build")
def inject_context(ctx: HookContext, **kw):
    return "当前时间：2026年3月。"  # 注入到 system prompt

@hooks.on("agent_end")
async def on_end(ctx: HookContext, duration, **kw):
    print(f"Agent 完成 耗时={duration:.2f}s")

@hooks.on("before_tool_call")
def log_tool(ctx: HookContext, **kw):
    print(f"调用工具: {kw.get('tool_name')}")

runner = ClawRunner("app", agent, svc, hooks=hooks)
```

**支持的 Hook（10 个）**：

| Hook | 触发时机 | 返回值效果 |
|------|---------|-----------|
| `before_agent_start` | Agent 开始前 | 非空则短路执行，直接返回 |
| `before_model_resolve` | 解析 LLM 前 | — |
| `before_prompt_build` | 构建 Prompt 前 | 字符串则注入 system prompt |
| `llm_input` | LLM 调用前 | — |
| `llm_output` | LLM 返回后 | — |
| `before_tool_call` | 工具调用前 | — |
| `after_tool_call` | 工具调用后 | — |
| `message_received` | 渠道收到消息 | — |
| `message_sent` | 渠道发出消息 | — |
| `agent_end` | Agent 执行完成 | — |

---

## 配置方式

### 配置文件（`tiny_adk.yaml`）

```yaml
llm:
  api_base: https://api.openai.com/v1
  api_key: sk-xxxxxxxx
  model: gpt-4o-mini
  temperature: 0.7
  max_tokens: 2000

runner:
  show_thinking: false
  show_request: false
  log_level: normal      # minimal | normal | verbose
```

### 环境变量

| 变量 | 说明 | 默认值 |
|------|------|-------|
| `TINY_ADK_API_BASE` | LLM API 地址 | — |
| `TINY_ADK_API_KEY` | API Key | — |
| `TINY_ADK_MODEL` | 模型名称 | `gpt-4` |
| `TINY_ADK_TEMPERATURE` | 温度 | `0.7` |
| `CLAW_WORKSPACE` | 文件工具工作目录 | cwd |
| `CLAW_BASH_TIMEOUT` | bash 工具超时秒数 | `30` |
| `TAVILY_API_KEY` | Tavily 搜索 API Key | — |

### 代码中直接创建

```python
from claw import OpenAILlm, LlmAgent

# 兼容 Ollama
llm = OpenAILlm(
    model="qwen2.5:7b",
    api_base="http://localhost:11434/v1",
    api_key="ollama",
)

# 兼容 Moonshot / Kimi
llm = OpenAILlm(
    model="moonshot-v1-8k",
    api_base="https://api.moonshot.cn/v1",
    api_key="sk-xxxxxxxx",
)
```

---

## 模块架构

```
python-claw/
├── claw/
│   ├── core/                  # 核心原语
│   │   ├── agents/            # BaseAgent, LlmAgent, SequentialAgent, LoopAgent
│   │   ├── flows/             # SimpleFlow（Reason-Act 循环）
│   │   ├── models/            # BaseLlm, OpenAILlm, LlmRequest/Response
│   │   ├── session.py         # Session, SessionService, SQLiteSessionService
│   │   ├── events.py          # Event, EventType
│   │   ├── tools.py           # BaseTool, Tool, @tool
│   │   └── memory/            # 记忆系统（可选）
│   │
│   ├── runner/                # ClawRunner（Session Lane + 重试循环）
│   ├── hooks/                 # HookRegistry（10 个生命周期钩子）
│   ├── auth/                  # AuthProfileStore（多 Key 轮换）
│   ├── compaction/            # SessionCompactor（上下文压缩）
│   ├── tool_policy/           # ToolPolicy（工具访问控制）
│   ├── plugins/               # PluginSpec / PluginRegistry（插件系统）
│   │
│   ├── subagent/              # SubagentRegistry + SpawnAgentTool
│   ├── tools/builtin/         # read_file, write_file, bash, web_search, ...
│   │
│   ├── channels/              # 渠道适配器
│   │   ├── base.py            # ChannelPlugin（抽象接口）
│   │   ├── discord/           # DiscordChannel
│   │   └── telegram/          # TelegramChannel
│   │
│   ├── routing/               # SessionKey, Router, RouteRule
│   ├── auto_reply/            # Dispatcher（消息分发）
│   ├── gateway/               # Gateway（FastAPI WebSocket 服务器）
│   └── cli/                   # CLI（claw agent/gateway/channels/session）
│
├── examples/
│   ├── run_chat.py            # 终端对话示例（4 种模式）
│   └── run_subagent.py        # 子代理 + 内置工具示例
├── tiny_adk.yaml              # 配置文件（示例）
└── requirements.txt
```

### 消息流

```
Discord/Telegram 消息
        │ channel.listen()
        ▼
  InboundMessage
        │ Dispatcher.dispatch()
        ▼
   Router.resolve()  → 找到 ClawRunner
        │
        ▼
  ClawRunner.run_async()
    ├── Session Lane（同 session 串行）
    ├── HookRegistry（生命周期钩子）
    ├── SimpleFlow（Reason-Act 循环）
    │   ├── build_request（消息 + 工具定义）
    │   ├── llm.generate_async（流式/非流式）
    │   └── execute_tool（工具调用）
    └── 重试（Context overflow / RateLimit / Auth error）
        │
        ▼
  MODEL_RESPONSE 事件
        │ channel.send()
        ▼
  Discord/Telegram 回复
```

---

## 当前状态

### 已实现

| 功能 | 状态 |
|------|------|
| LlmAgent + Reason-Act 循环 | ✅ |
| SequentialAgent / LoopAgent 编排 | ✅ |
| `@tool` 装饰器 + `BaseTool` | ✅ |
| Session（内存 + SQLite 持久化） | ✅ |
| ClawRunner（Session Lane + 重试） | ✅ |
| 多 API Key 轮换（AuthProfileStore） | ✅ |
| 上下文压缩（SessionCompactor） | ✅ |
| 工具访问控制（ToolPolicy） | ✅ |
| 插件系统（PluginSpec/Registry） | ✅ |
| HookRegistry（10 个生命周期钩子） | ✅ |
| Discord 渠道 | ✅ |
| Telegram 渠道 | ✅ |
| 消息路由（Router/RouteRule） | ✅ |
| 消息分发（Dispatcher） | ✅ |
| WebSocket 网关（FastAPI） | ✅ |
| CLI（claw agent/gateway/channels） | ✅ |
| 子代理系统（SubagentRegistry） | ✅ |
| 内置工具（bash/文件/web） | ✅ |

### 路线图

| 功能 | 优先级 | 说明 |
|------|-------|------|
| Token 感知压缩 | P1 | 主动估算 token，超窗前触发压缩 |
| 补全 26 个 Hooks | P1 | 补充 subagent_spawning、session_start/end 等 |
| Slack 渠道 | P1 | slack-sdk 适配 |
| 多工具调用批处理修复 | P1 | 修复多工具并发时的消息顺序问题 |
| ACP 外部 Agent 协议 | P2 | 标准化外部 Agent 接入 |
| Skill 文件系统 | P2 | 扫描 SKILL.md 自动注入 system prompt |
| Docker 沙箱 | P2 | bash 工具隔离执行 |

---

## License

MIT