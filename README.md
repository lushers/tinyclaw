# TinyClaw

OpenClaw 的 Python 学习实现，基于 `tiny_adk` 核心原语，提供从单机 Agent 对话到多渠道（Discord / Telegram）接入的完整工具链。

参考实现：[OpenClaw](https://github.com/openclaw/openclaw) · [nanobot](https://github.com/HKUDS/nanobot.git)

---

## 目录

- [快速上手](#快速上手)
- [核心概念](#核心概念)
- [内置工具集](#内置工具集)
- [Skills 技能系统](#skills-技能系统)
- [MCP 工具集成](#mcp-工具集成)
- [子代理模式](#子代理模式)
- [Hook 生命周期](#hook-生命周期)
- [多渠道 Gateway](#多渠道-gateway)
- [完整配置参考](#完整配置参考)
- [模块架构](#模块架构)
- [单元测试](#单元测试)
- [当前状态](#当前状态)

---

## 快速上手

### 安装

```bash
pip install -r requirements.txt
```

### 最小配置

创建 `tiny_adk.yaml`（项目根目录）：

```yaml
llm:
  api_base: https://api.openai.com/v1
  api_key: sk-xxxxxxxx
  model: gpt-4o-mini
```

或通过环境变量：

```bash
export TINY_ADK_API_BASE=https://api.openai.com/v1
export TINY_ADK_API_KEY=sk-xxxxxxxx
export TINY_ADK_MODEL=gpt-4o-mini
```

> 兼容任何 OpenAI 格式接口：Ollama、vLLM、Moonshot、Kimi、MiniMax 等。

### 运行

```bash
# 终端交互模式（单次或多轮对话）
python -m claw agent

# 启动多渠道网关服务（读取 tiny_adk.yaml 自动构建完整管道）
python -m claw gateway

# 查看所有命令
python -m claw --help
```

---

## 核心概念

### Agent

```python
from claw import LlmAgent, SequentialAgent, LoopAgent

# 单 LLM Agent（Reason-Act 循环）
agent = LlmAgent(
    name="assistant",
    instruction="你是一个全能助手",
    model=llm,
    tools=[web_search, bash],
    max_iterations=8,
)

# 顺序流水线（不调用 LLM，编排子 Agent 依次执行）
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
from claw import tool, BaseTool

# 方式 1：@tool 装饰器（推荐，最简洁）
@tool(description="查询城市天气")
def get_weather(city: str) -> str:
    """
    Args:
        city: 城市名称，如 '北京'
    """
    return f"{city}: 晴，25°C"

# 方式 2：继承 BaseTool（适合复杂工具，自定义 JSON Schema）
class MyTool(BaseTool):
    name: str = "my_tool"
    description: str = "自定义工具"

    async def run_async(self, args: dict, context=None) -> str:
        return f"处理结果: {args.get('input')}"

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

工具调用前框架会自动做参数验证（必填检查 + 类型检查），失败时返回带自我修正提示的错误消息。

### Session（会话）

```python
from claw import SessionService, SQLiteSessionService

svc = SessionService()                    # 内存会话（重启丢失）
svc = SQLiteSessionService("sessions.db") # SQLite 持久化（推荐生产使用）
```

### ClawRunner

```python
from claw import ClawRunner, AuthProfileStore, AuthProfile

runner = ClawRunner(
    app_name="myapp",
    agent=agent,
    session_service=svc,
    hooks=hooks,                     # 可选：生命周期钩子
    auth_profiles=AuthProfileStore([ # 可选：多 API Key 轮换
        AuthProfile(api_key="key-1", api_base="https://..."),
        AuthProfile(api_key="key-2", api_base="https://..."),
    ]),
)
```

---

## 内置工具集

```python
from claw.tools.builtin import (
    read_file, write_file, edit_file, list_files,  # 文件系统
    bash,                                           # Shell 执行
    web_search, web_fetch,                          # 网络
    message,                                        # 主动推送消息
)
```

| 工具 | 说明 | 关键参数 |
|------|------|---------|
| `read_file` | 读取文件内容，支持行范围 | `path`, `start_line`, `end_line` |
| `write_file` | 写入/创建文件，自动创建父目录 | `path`, `content` |
| `edit_file` | 精确字符串替换，未找到时给出 diff 相似提示 | `path`, `old_string`, `new_string` |
| `list_files` | 列目录，支持 glob 过滤和递归 | `path`, `pattern`, `recursive` |
| `bash` | 执行 Shell 命令，stdout/stderr 分开，三层安全过滤 | `command`, `timeout`, `workdir` |
| `web_search` | 搜索网页（Brave > Tavily 优先级，需配置 API Key） | `query`, `max_results` |
| `web_fetch` | 抓取 URL 内容，自动剥离 HTML 标签 | `url`, `max_chars` |
| `message` | LLM 主动向当前会话推送中间消息 | `content` |

**安全机制**：
- 文件工具路径限制在 `CLAW_WORKSPACE` 内，防路径穿越
- `bash` 有三层防护：正则黑名单（7 种危险模式）+ 60s 超时 + 输出截断（10000 字符）
- `web_search` 未配置 API Key 时返回带申请链接的明确错误提示

---

## Skills 技能系统

Skills 是**给 Agent 读的 Markdown 知识文档**，告诉 Agent 如何使用已有工具完成特定领域任务，不同于代码插件。

### 渐进式加载（三级披露）

| 级别 | 内容 | 时机 |
|------|------|------|
| Level 1 | 所有可用 skill 的摘要（name + description） | 始终注入 system prompt |
| Level 2 | SKILL.md 完整正文 | `always: true` 的 skill 自动加载；或在 `skills.active` 中指定 |
| Level 3 | SKILL.md 中引用的脚本/文档 | Agent 自行调用 `read_file` 按需读取 |

### 内置 Skills

| Skill | always | 前置要求 | 说明 |
|-------|--------|---------|------|
| `memory` | ✅ | 无 | 用 MEMORY.md 在对话间持久化记忆用户偏好 |
| `coding` | ❌ | 无 | 代码开发工作流（read → edit → test） |
| `web` | ❌ | 搜索 API Key | web_search / web_fetch 使用指南 |

### 自定义 Skill

在 `{workspace}/skills/{name}/SKILL.md` 放置文件即可，会自动覆盖同名内置 skill：

```
workspace/
└── skills/
    └── my_skill/
        └── SKILL.md
```

```markdown
---
name: my_skill
description: "我的自定义技能"
always: false
metadata:
  nanobot:
    emoji: "🛠️"
    requires:
      bins: ["git"]        # 需要 git 命令存在
      env: ["MY_API_KEY"]  # 需要环境变量
---

# My Skill

...使用指南...
```

### 代码使用

```python
from claw.skills import SkillsLoader

loader = SkillsLoader(workspace=Path("./workspace"))

# Level 1 摘要（适合放在 system prompt）
print(loader.build_skills_summary())

# Level 2 完整内容（指定技能名）
print(loader.load_skill("coding"))

# 构建完整 context（always skills + 指定 active skills）
ctx = loader.build_instruction_context(enabled_skills=["coding", "web"])
```

---

## MCP 工具集成

通过 [Model Context Protocol](https://modelcontextprotocol.io/) 将任意 MCP 服务器的工具透明接入 Agent，无需编写适配代码。

```bash
pip install mcp
```

在 `tiny_adk.yaml` 中配置：

```yaml
mcp:
  tool_timeout: 30
  servers:
    - name: github
      type: stdio
      command: npx
      args: ["-y", "@modelcontextprotocol/server-github"]
      env:
        GITHUB_TOKEN: "ghp_..."
    - name: myservice
      type: http
      url: "http://localhost:3000/mcp"
```

工具名自动添加 `mcp_{server}_` 前缀（如 `mcp_github_create_issue`）。

---

## 子代理模式

```python
from claw import LlmAgent, SubagentRegistry, SessionService

svc = SessionService()

math_agent   = LlmAgent(name="math_expert",  description="数学计算专家", ...)
writer_agent = LlmAgent(name="writer",        description="写作创意专家", ...)

registry = SubagentRegistry(svc)
registry.register(math_agent, writer_agent)

host = LlmAgent(
    name="coordinator",
    instruction="遇到数学问题委托给 math_expert，写作问题委托给 writer。",
    model=llm,
    tools=[registry.make_spawn_tool()],
)
```

- 每次孵化创建独立子会话（上下文隔离）
- 嵌套深度限制（默认 3 层），防止无限递归
- 子代理结果以字符串形式返回给宿主 Agent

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

@hooks.on("before_tool_call")
def log_tool(ctx: HookContext, **kw):
    print(f"调用工具: {kw.get('tool_name')}")

runner = ClawRunner("app", agent, svc, hooks=hooks)
```

**支持的 Hook（10 个）**：

| Hook | 触发时机 | 返回值效果 |
|------|---------|-----------|
| `before_agent_start` | Agent 开始前 | 非空则短路，直接返回 |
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

## 多渠道 Gateway

`claw gateway` 读取 `tiny_adk.yaml` 自动构建完整管道：

```
tiny_adk.yaml
     │
     ├── llm ──→ OpenAILlm
     ├── agent ─→ LlmAgent（含工具 + Skills context）
     ├── mcp ──→ MCPToolWrapper[]（可选）
     │
     ▼
ClawRunner → Router → Dispatcher
     │                    │
     ▼                    ▼
MessageBus ←──────── ChannelManager
                          │
              ┌───────────┴───────────┐
              ▼                       ▼
       DiscordChannel          TelegramChannel
```

### MessageBus 模式（推荐）

所有渠道通过 `asyncio.Queue` 解耦，Dispatcher 并发处理多渠道消息：

```bash
python -m claw gateway          # 读 tiny_adk.yaml，mode=bus
python -m claw gateway --mode callback  # 旧版直连模式
```

### 渠道特性

| 特性 | Discord | Telegram |
|------|---------|---------|
| 触发方式 | `!` 前缀 / @mention / DM | 所有消息（可配置） |
| Typing 提示 | ✅（持续循环，每 8s） | ✅ |
| ACL 白名单 | ✅ | ✅ |
| 消息去重 | ✅ | ✅ |
| 附件下载 | ✅（< 20MB） | — |
| 实现方式 | 原生 WebSocket（无 discord.py） | python-telegram-bot |

---

## 完整配置参考

`tiny_adk.yaml` 所有可配置项：

```yaml
# ── 工作空间 ──────────────────────────────────────────────────────────────────
workspace:
  path: "./workspace"          # 文件工具和 bash 的根目录（自动创建）
                               # 环境变量 CLAW_WORKSPACE 优先级更高

# ── 搜索 API ──────────────────────────────────────────────────────────────────
search:
  brave_api_key: ""            # Brave Search：https://brave.com/search/api/
  tavily_api_key: ""           # Tavily：https://tavily.com/
                               # 优先级：Brave > Tavily；环境变量优先于 yaml

# ── LLM ──────────────────────────────────────────────────────────────────────
llm:
  api_base: https://api.openai.com/v1
  api_key: sk-xxxxxxxx
  model: gpt-4o-mini
  temperature: 0.7
  max_tokens: 2000
  timeout: 60.0

# ── Runner ────────────────────────────────────────────────────────────────────
runner:
  show_thinking: false         # 打印 LLM 思考过程
  show_request: false          # 打印完整请求体（调试用）
  max_iterations: 10           # Reason-Act 最大循环次数

# ── Agent ─────────────────────────────────────────────────────────────────────
agent:
  name: "claw"
  # instruction: |             # 不填则使用内置 system_prompt.md（推荐）
  #   你是 Claw，...

  tools:                       # 工具开关（括号内为默认值）
    web_search: true           # [true]  搜索引擎（需配置搜索 API Key）
    web_fetch:  true           # [true]  读取网页内容
    message:    true           # [true]  LLM 主动推送中间消息
    bash:       false          # [false] 执行 shell 命令 ⚠️ 安全风险
    file_read:  false          # [false] 读取 workspace 内文件
    file_write: false          # [false] 写入 workspace 内文件
    edit_file:  false          # [false] 编辑 workspace 内文件
    list_files: false          # [false] 列出 workspace 目录内容

# ── Skills ───────────────────────────────────────────────────────────────────
skills:
  enabled: true
  active: []                   # 额外激活的 skill（always: true 的自动激活）
  # active:
  #   - coding
  #   - web

# ── MCP 服务器 ────────────────────────────────────────────────────────────────
mcp:
  tool_timeout: 30             # 单工具调用超时（秒）
  servers: []
  # servers:
  #   - name: github
  #     type: stdio            # stdio | http
  #     command: npx
  #     args: ["-y", "@modelcontextprotocol/server-github"]
  #     env:
  #       GITHUB_TOKEN: "ghp_..."

# ── 渠道 ──────────────────────────────────────────────────────────────────────
channels:
  discord:
    enabled: false
    token: "Bot Token（不含 Bot 前缀）"   # 或设置 DISCORD_BOT_TOKEN
    account_id: "claw_bot"
    command_prefix: "!"
    allowlist: ["*"]           # "*" 允许所有用户；或填具体 Discord user_id

  telegram:
    enabled: false
    token: "123456:ABC-xyz"    # 或设置 TELEGRAM_BOT_TOKEN
    account_id: "claw_bot"
    allowlist: ["*"]

# ── Gateway ───────────────────────────────────────────────────────────────────
gateway:
  host: "127.0.0.1"            # 对外服务改为 "0.0.0.0"
  port: 18789
  mode: "bus"                  # bus（推荐）| callback（旧版兼容）
  db: "./sessions.db"          # SQLite 会话数据库路径
  send_tool_hints: true        # 向用户发送工具调用提示
  send_progress: false         # 向用户发送中间进度消息
```

### 环境变量

| 变量 | 说明 | 默认值 |
|------|------|-------|
| `TINY_ADK_API_BASE` | LLM API 地址 | — |
| `TINY_ADK_API_KEY` | LLM API Key | — |
| `TINY_ADK_MODEL` | 模型名称 | `gpt-4` |
| `BRAVE_API_KEY` | Brave Search API Key | — |
| `TAVILY_API_KEY` | Tavily Search API Key | — |
| `CLAW_WORKSPACE` | 文件工具根目录 | `./workspace` |
| `CLAW_BASH_TIMEOUT` | bash 工具超时（秒） | `60` |
| `DISCORD_BOT_TOKEN` | Discord Bot Token | — |
| `TELEGRAM_BOT_TOKEN` | Telegram Bot Token | — |

---

## 模块架构

```
tinyclaw/
├── tiny_adk/                  # 核心原语层
│   ├── agents/                # BaseAgent, LlmAgent, SequentialAgent, LoopAgent
│   ├── flows/                 # SimpleFlow（Reason-Act 循环 + 工具调用）
│   ├── models/                # BaseLlm, OpenAILlm
│   ├── session.py             # Session, SessionService, SQLiteSessionService
│   ├── tools.py               # BaseTool, Tool, @tool, validate_args()
│   └── memory/                # 向量记忆系统（可选）
│
└── claw/                      # 生产增强层
    ├── runner/                # ClawRunner（Session Lane + 重试 + 钩子）
    ├── hooks/                 # HookRegistry（10 个生命周期钩子）
    ├── auth/                  # AuthProfileStore（多 API Key 轮换）
    ├── compaction/            # SessionCompactor（上下文截断/摘要）
    ├── tool_policy/           # ToolPolicy（工具访问控制管道）
    ├── plugins/               # PluginSpec / PluginRegistry
    ├── subagent/              # SubagentRegistry + SpawnAgentTool
    │
    ├── tools/builtin/         # 内置工具集
    │   ├── file_tools.py      # read_file, write_file, edit_file, list_files
    │   ├── bash_tool.py       # bash（三层安全 + stdout/stderr 分离）
    │   ├── web_tools.py       # web_search（Brave/Tavily）, web_fetch
    │   └── message_tool.py    # message（LLM 主动推送，ContextVar 注入）
    │
    ├── skills/                # Skills 技能系统
    │   ├── loader.py          # SkillsLoader（frontmatter + 渐进式加载）
    │   └── builtin/           # memory / coding / web
    │
    ├── tools/mcp.py           # MCP 集成（MCPToolWrapper + connect_mcp_servers）
    │
    ├── channels/              # 渠道适配器
    │   ├── base.py            # ChannelPlugin（ACL + 去重 + typing）
    │   ├── bus.py             # MessageBus（asyncio.Queue 解耦）
    │   ├── manager.py         # ChannelManager（生命周期 + 出站分发）
    │   ├── discord/           # 原生 WebSocket 实现
    │   └── telegram/          # python-telegram-bot
    │
    ├── routing/               # SessionKey, Router, RouteRule
    ├── auto_reply/            # Dispatcher（message 工具回调注入）
    ├── gateway/               # Gateway（FastAPI HTTP + WebSocket）
    ├── templates/             # system_prompt.md（默认人格）
    └── cli/                   # claw agent / gateway / channels / session
```

### 消息流（bus 模式）

```
Discord / Telegram
      │  channel.listen() → 发布到 bus.inbound
      ▼
  MessageBus.inbound
      │  Dispatcher.run_from_bus()
      ▼
  Router.resolve() → ClawRunner
      │
      ├── Session Lane（同 session 串行）
      ├── HookRegistry 钩子
      ├── SimpleFlow Reason-Act 循环
      │     ├── validate_args()（参数验证）
      │     ├── tool.run_async()
      │     └── message 工具 → bus.outbound（主动推送）
      └── MODEL_RESPONSE 事件
            │  发布到 bus.outbound
            ▼
      MessageBus.outbound
            │  ChannelManager._dispatch_outbound()
            ▼
      channel.send() → Discord / Telegram
```

---

## 单元测试

```bash
# 运行全部测试（113 个用例，无需额外依赖）
python -m unittest discover -s tests -p "test_*.py" -v

# 运行单个模块
python -m unittest tests.test_file_tools -v
python -m unittest tests.test_bash_tool -v
python -m unittest tests.test_web_tools -v
python -m unittest tests.test_validate_args -v
python -m unittest tests.test_message_tool -v
python -m unittest tests.test_skills_loader -v
python -m unittest tests.test_mcp_tool -v
python -m unittest tests.test_workspace -v
```

| 测试文件 | 覆盖内容 | 用例数 |
|---------|---------|-------|
| `test_file_tools` | edit_file difflib 提示、路径穿越、行范围读取 | 17 |
| `test_bash_tool` | 黑名单过滤、stdout/stderr 分离、超时 | 21 |
| `test_web_tools` | Brave/Tavily mock、无 Key 提示、DDG 已移除 | 11 |
| `test_validate_args` | 必填缺失、类型检查、通过场景 | 12 |
| `test_message_tool` | ContextVar 隔离、回调注入、空内容 | 9 |
| `test_skills_loader` | 内置 skills、可用性检测、用户覆盖 | 16 |
| `test_mcp_tool` | schema 透传、超时、session 报错、假 mcp 模块 | 15 |
| `test_workspace` | 5 种穿越防护、env 热切换、bash workdir | 12 |

---

## 当前状态

### 已实现

| 功能 | 状态 |
|------|------|
| LlmAgent + Reason-Act 循环 | ✅ |
| SequentialAgent / LoopAgent 编排 | ✅ |
| `@tool` 装饰器 + `BaseTool` | ✅ |
| 工具参数统一验证（JSON Schema） | ✅ |
| Session（内存 + SQLite 持久化） | ✅ |
| ClawRunner（Session Lane + 重试） | ✅ |
| 多 API Key 轮换（AuthProfileStore） | ✅ |
| 上下文压缩（SessionCompactor） | ✅ |
| 工具访问控制（ToolPolicy） | ✅ |
| 插件系统（PluginSpec/Registry） | ✅ |
| HookRegistry（10 个生命周期钩子） | ✅ |
| 子代理系统（SubagentRegistry） | ✅ |
| Discord 渠道（原生 WebSocket） | ✅ |
| Telegram 渠道 | ✅ |
| MessageBus 解耦架构 | ✅ |
| ChannelManager（生命周期 + 出站路由） | ✅ |
| 消息路由（Router/RouteRule） | ✅ |
| 消息分发（Dispatcher） | ✅ |
| WebSocket 网关（FastAPI） | ✅ |
| CLI（claw agent/gateway/channels） | ✅ |
| 内置工具集（bash/文件/web/message） | ✅ |
| Skills 技能系统（frontmatter + 渐进加载） | ✅ |
| MCP 工具集成 | ✅ |
| Workspace 统一工作目录 | ✅ |
| 搜索后端（Brave / Tavily） | ✅ |
| 单元测试（113 用例） | ✅ |

### 路线图

| 功能 | 优先级 | 说明 |
|------|-------|------|
| Token 感知压缩 | P1 | 主动估算 token，超窗前触发压缩 |
| 补全 26 个 Hooks | P1 | 补充 subagent_spawning、session_start/end 等 |
| Slack 渠道 | P1 | slack-sdk 适配 |
| Docker 沙箱 bash | P2 | bash 工具在容器内隔离执行 |
| ACP 外部 Agent 协议 | P2 | 标准化外部 Agent 接入 |
| 向量记忆集成 | P2 | sentence-transformers 长期记忆 |

---

## License

MIT
