"""
claw/cli/main.py - 命令行接口

对应 OpenClaw src/cli/
提供四个核心命令：
  claw agent      与 Agent 对话（终端交互模式）
  claw gateway    启动网关服务（读取 tiny_adk.yaml 自动构建管道）
  claw channels   查询渠道状态
  claw session    会话管理（列出/清除）

安装：pip install click
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    import click
    CLICK_AVAILABLE = True
except ImportError:
    CLICK_AVAILABLE = False


def _require_click():
    if not CLICK_AVAILABLE:
        print("click is required. Install: pip install click", file=sys.stderr)
        sys.exit(1)


# ==================== CLI 入口 ====================

def create_cli():
    """构建并返回 Click CLI 应用。"""
    _require_click()

    @click.group()
    @click.version_option(version="0.1.0", prog_name="claw")
    def cli():
        """python-claw - OpenClaw Python 实现"""

    # ── agent 命令 ────────────────────────────────────────────

    @cli.command()
    @click.option("--model", "-m", default=None, help="模型名称（如 gpt-4o-mini）")
    @click.option("--system", "-s", default="You are a helpful assistant.", help="系统提示词")
    @click.option("--session", default="cli-session", help="Session ID")
    @click.option("--stream/--no-stream", default=True, help="流式输出")
    @click.option("--message", "-M", default=None, help="单次消息（非交互模式）")
    def agent(model, system, session, stream, message):
        """与 Agent 对话（终端交互模式）。"""
        asyncio.run(_run_agent(model=model, system=system, session_id=session, stream=stream, one_shot=message))

    # ── gateway 命令 ─────────────────────────────────────────

    @cli.command()
    @click.option("--host", default=None, help="绑定地址（覆盖 YAML 配置）")
    @click.option("--port", "-p", default=None, type=int, help="端口号（覆盖 YAML 配置）")
    @click.option("--config", "-c", default=None, help="配置文件路径（默认 tiny_adk.yaml）")
    @click.option("--verbose", "-v", is_flag=True, default=False, help="显示详细日志")
    @click.option("--mode", type=click.Choice(["bus", "callback"]), default=None,
                  help="运行模式：bus（推荐）或 callback（兼容）")
    def gateway(host, port, config, verbose, mode):
        """
        启动 claw 网关服务。

        从 tiny_adk.yaml 读取渠道和 Agent 配置，自动构建消息管道并启动服务。
        等同于 nanobot gateway 命令。

        
        配置示例（tiny_adk.yaml）：
          channels:
            discord:
              enabled: true
              token: "Bot MTxxxxxx..."
            telegram:
              enabled: true
              token: "123456:ABC..."
          gateway:
            host: "0.0.0.0"
            port: 18789
        """
        if verbose:
            logging.basicConfig(level=logging.DEBUG)
        else:
            logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
        asyncio.run(_run_gateway(host=host, port=port, config_path=config, mode=mode))

    # ── channels 命令 ────────────────────────────────────────

    @cli.command()
    @click.option("--config", "-c", default=None, help="配置文件路径")
    def channels(config):
        """查询所有已配置渠道的连接状态。"""
        asyncio.run(_check_channels(config_path=config))

    # ── session 命令 ─────────────────────────────────────────

    @cli.group()
    def session():
        """会话管理命令。"""

    @session.command("list")
    @click.option("--app", default="claw", help="应用名称")
    @click.option("--user", default="default", help="用户 ID")
    @click.option("--db", default="./sessions.db", help="SQLite 数据库路径")
    def session_list(app, user, db):
        """列出指定用户的所有会话。"""
        from tiny_adk import SQLiteSessionService
        svc = SQLiteSessionService(db)
        sessions = svc.list_sessions_sync(app, user)
        if not sessions:
            click.echo("No sessions found.")
            return
        click.echo(f"Sessions for app={app!r} user={user!r}:")
        for s in sessions:
            click.echo(f"  {s.session_id}  ({len(s.events)} events)")

    @session.command("clear")
    @click.argument("session_id")
    @click.option("--app", default="claw", help="应用名称")
    @click.option("--user", default="default", help="用户 ID")
    @click.option("--db", default="./sessions.db", help="SQLite 数据库路径")
    @click.confirmation_option(prompt="确认清除此 session？")
    def session_clear(session_id, app, user, db):
        """清除指定会话的历史记录。"""
        from tiny_adk import SQLiteSessionService
        svc = SQLiteSessionService(db)
        ok = svc.delete_session_sync(app, user, session_id)
        click.echo(f"{'Cleared' if ok else 'Not found'}: {session_id}")

    return cli


# ==================== 命令实现 ====================

async def _run_agent(
    model: str | None,
    system: str,
    session_id: str,
    stream: bool,
    one_shot: str | None,
) -> None:
    """Agent 对话逻辑（复用 ClawRunner）。"""
    _require_click()
    from claw import LlmAgent, OpenAILlm, ClawRunner
    from tiny_adk import SQLiteSessionService, EventType

    cfg = _load_yaml_config()
    llm_cfg = cfg.get("llm", {})

    api_key = os.environ.get("OPENAI_API_KEY") or llm_cfg.get("api_key", "EMPTY")
    api_base = os.environ.get("OPENAI_API_BASE") or llm_cfg.get("api_base", "https://api.openai.com/v1")
    model = model or os.environ.get("CLAW_MODEL") or llm_cfg.get("model", "gpt-4o-mini")

    llm = OpenAILlm(model=model, api_key=api_key, api_base=api_base)
    agent_cfg = cfg.get("agent", {})
    agent = LlmAgent(
        name=agent_cfg.get("name", "assistant"),
        instruction=system or agent_cfg.get("instruction", "You are a helpful assistant."),
        model=llm,
    )
    svc = SQLiteSessionService("./sessions.db")
    runner = ClawRunner("claw", agent, svc)

    if not svc.get_session_sync("claw", "default", session_id):
        svc.create_session_sync("claw", "default", session_id)

    async def chat(message: str) -> None:
        click.echo("")
        async for event in runner.run_async("default", session_id, message, stream=stream):
            if event.event_type == EventType.MODEL_RESPONSE_DELTA and stream:
                click.echo(event.content or "", nl=False)
            elif event.event_type == EventType.MODEL_RESPONSE and not getattr(event, "partial", False):
                if not stream:
                    click.echo(event.content or "")
        if stream:
            click.echo("")

    if one_shot:
        await chat(one_shot)
        return

    click.echo(f"python-claw agent (model={model}, session={session_id})")
    click.echo("Type 'exit' or Ctrl+C to quit.\n")
    while True:
        try:
            user_input = click.prompt("You", prompt_suffix=" > ")
        except (KeyboardInterrupt, EOFError):
            click.echo("\nBye!")
            break
        if user_input.lower() in ("exit", "quit", "q"):
            break
        await chat(user_input)


async def _run_gateway(
    host: str | None,
    port: int | None,
    config_path: str | None,
    mode: str | None,
) -> None:
    """
    网关启动逻辑（借鉴 nanobot gateway 命令）。

    从 tiny_adk.yaml 的 channels/gateway/agent/llm 四个 section 读取配置，
    自动构建 Agent → Runner → Router → Dispatcher → ChannelManager → Gateway
    完整管道，并启动服务。
    """
    _require_click()
    from claw import (
        LlmAgent, ClawRunner, SQLiteSessionService,
        Router, Dispatcher, Gateway,
        MessageBus, ChannelManager,
    )

    cfg = _load_yaml_config(config_path)

    # ── Workspace ─────────────────────────────────────────────────
    ws_cfg = cfg.get("workspace", {})
    ws_path_str = (
        os.environ.get("CLAW_WORKSPACE")
        or ws_cfg.get("path", "./workspace")
    )
    workspace = Path(ws_path_str).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    os.environ["CLAW_WORKSPACE"] = str(workspace)
    click.echo(f"    工作目录  : {workspace}")

    # ── Search API Keys（env 优先，yaml 兜底）────────────────────
    search_cfg = cfg.get("search", {})
    _brave_key = os.environ.get("BRAVE_API_KEY") or search_cfg.get("brave_api_key", "")
    _tavily_key = os.environ.get("TAVILY_API_KEY") or search_cfg.get("tavily_api_key", "")
    if _brave_key:
        os.environ["BRAVE_API_KEY"] = _brave_key
    if _tavily_key:
        os.environ["TAVILY_API_KEY"] = _tavily_key

    _search_backend = "Brave" if _brave_key else ("Tavily" if _tavily_key else "未配置")
    click.echo(f"    搜索后端  : {_search_backend}")

    # ── LLM & Agent ──────────────────────────────────────────────
    llm_cfg = cfg.get("llm", {})
    api_key = os.environ.get("TINY_ADK_API_KEY") or llm_cfg.get("api_key", "EMPTY")
    api_base = os.environ.get("TINY_ADK_API_BASE") or llm_cfg.get("api_base", "")
    model_name = os.environ.get("TINY_ADK_MODEL") or llm_cfg.get("model", "gpt-4o-mini")

    from claw import OpenAILlm
    llm = OpenAILlm(
        model=model_name,
        api_key=api_key,
        api_base=api_base,
        show_thinking=cfg.get("runner", {}).get("show_thinking", False),
        show_request=cfg.get("runner", {}).get("show_request", False),
    )

    agent_cfg = cfg.get("agent", {})
    skills_cfg = cfg.get("skills", {})
    agent = _build_gateway_agent(
        llm=llm,
        agent_cfg=agent_cfg,
        max_iterations=cfg.get("runner", {}).get("max_iterations", 10),
        workspace=workspace,
        skills_cfg=skills_cfg,
    )

    # ── Session & Runner ──────────────────────────────────────────
    db_path = cfg.get("gateway", {}).get("db", "./sessions.db")
    svc = SQLiteSessionService(db_path)
    runner = ClawRunner(agent_cfg.get("name", "claw_bot"), agent, svc)
    router = Router(default_runner=runner)

    # ── Gateway 配置 ──────────────────────────────────────────────
    gw_cfg = cfg.get("gateway", {})
    final_host = host or gw_cfg.get("host", "127.0.0.1")
    final_port = port or gw_cfg.get("port", 18789)
    final_mode = mode or gw_cfg.get("mode", "bus")
    send_tool_hints = gw_cfg.get("send_tool_hints", True)
    send_progress = gw_cfg.get("send_progress", False)

    # ── MCP 服务器连接（可选）────────────────────────────────────
    mcp_servers: list[dict] = cfg.get("mcp", {}).get("servers", [])
    if mcp_servers:
        from contextlib import AsyncExitStack
        _mcp_stack = AsyncExitStack()
        try:
            from claw.tools.mcp import connect_mcp_servers
            mcp_tools = await connect_mcp_servers(
                mcp_servers, _mcp_stack,
                tool_timeout=cfg.get("mcp", {}).get("tool_timeout", 30),
            )
            if mcp_tools:
                agent.tools = list(agent.tools or []) + mcp_tools
                click.echo(f"    MCP 工具  : {len(mcp_tools)} 个（来自 {len(mcp_servers)} 个服务器）")
        except ImportError as exc:
            click.echo(f"⚠️  MCP 跳过（{exc}）")
        except Exception as exc:
            click.echo(f"⚠️  MCP 连接失败: {exc}")

    # ── Channels ──────────────────────────────────────────────────
    channels_cfg: dict[str, Any] = cfg.get("channels", {})
    if not channels_cfg:
        click.echo(
            "⚠️  tiny_adk.yaml 中未配置任何渠道（channels 节为空）。\n"
            "   请参考下方示例添加配置后重新运行。\n"
        )
        click.echo(_CHANNELS_CONFIG_EXAMPLE)
        return

    if final_mode == "bus":
        bus = MessageBus()
        dispatcher = Dispatcher(router, svc, send_typing=True)
        manager = ChannelManager(bus, send_tool_hints=send_tool_hints, send_progress=send_progress)
        _register_channels(manager, channels_cfg, use_bus=True)
        gw = Gateway(dispatcher=dispatcher, channel_manager=manager, bus=bus)
    else:
        dispatcher = Dispatcher(router, svc, send_typing=True)
        manager = ChannelManager(send_tool_hints=send_tool_hints, send_progress=send_progress)
        _register_channels(manager, channels_cfg, use_bus=False)
        gw = Gateway(dispatcher=dispatcher, channel_manager=manager)

    # ── 启动 ──────────────────────────────────────────────────────
    enabled = manager.enabled_channels
    if not enabled:
        click.echo("⚠️  没有渠道成功加载（检查 token 和依赖是否安装）")
        return

    tool_names = [t.name for t in (agent.tools or [])]
    click.echo(f"🚀  claw gateway 启动中（模式={final_mode}）")
    click.echo(f"    模型    : {model_name}")
    click.echo(f"    渠道    : {', '.join(enabled)}")
    click.echo(f"    监听    : http://{final_host}:{final_port}")
    click.echo(f"    工具    : {', '.join(tool_names) or '（无）'}")
    click.echo(f"    tool hints : {send_tool_hints}  progress : {send_progress}")
    click.echo("")

    try:
        await gw.run(host=final_host, port=final_port)
    except KeyboardInterrupt:
        click.echo("\n已停止。")


async def _check_channels(config_path: str | None) -> None:
    """渠道状态检查（异步）。"""
    _require_click()
    from claw import ChannelManager, MessageBus

    cfg = _load_yaml_config(config_path)
    channels_cfg: dict[str, Any] = cfg.get("channels", {})
    if not channels_cfg:
        click.echo("tiny_adk.yaml 中未配置任何渠道。")
        return

    manager = ChannelManager()
    _register_channels(manager, channels_cfg, use_bus=False)

    if not manager.enabled_channels:
        click.echo("没有渠道成功加载。")
        return

    click.echo("渠道状态检查中...\n")
    statuses = await manager.get_status_all()
    for ch_id, info in statuses.items():
        connected = "✓" if info.get("connected") else "✗"
        detail = info.get("detail", "")
        click.echo(f"  [{connected}] {ch_id:<12}  {detail}")


# ==================== 辅助函数 ====================

# ── System prompt 模板路径 ────────────────────────────────────────────────────
_TEMPLATE_DIR = Path(__file__).parent.parent / "templates"
_SYSTEM_PROMPT_FILE = _TEMPLATE_DIR / "system_prompt.md"


def _load_system_prompt() -> str:
    """从 claw/templates/system_prompt.md 读取系统提示词。"""
    try:
        return _SYSTEM_PROMPT_FILE.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        logging.getLogger(__name__).warning(
            "system_prompt.md not found at %s, using empty prompt", _SYSTEM_PROMPT_FILE
        )
        return ""


def get_time_context() -> str:
    """获取当前时间上下文（北京时间）。"""
    try:
        import pytz
        bj_tz = pytz.timezone("Asia/Shanghai")
        now = datetime.now(bj_tz)
    except ImportError:
        now = datetime.now()

    return (
        "\n---\n"
        "### Current Time Information\n"
        f"- **Current Time**: {now.strftime('%A, %B %d, %Y %H:%M:%S')}\n"
        f"- **Timezone**: Asia/Shanghai (UTC+8)\n"
        f"- **ISO Format**: {now.isoformat()}\n"
    )


def _build_gateway_agent(
    llm: Any,
    agent_cfg: dict,
    max_iterations: int,
    workspace: Path | None = None,
    skills_cfg: dict | None = None,
) -> Any:
    """
    构建 gateway 默认 Agent。

    工具开关（yaml agent.tools 节）：
      web_search: true    搜索引擎（默认开启）
      web_fetch:  true    网页内容读取（默认开启）
      message:    true    主动发送消息（默认开启）
      bash:       false   执行 shell 命令（默认关闭，有安全风险）
      file_read:  false   读取本地文件（默认关闭）
      file_write: false   写入本地文件（默认关闭）
      edit_file:  false   编辑本地文件（默认关闭）
      list_files: false   列出目录内容（默认关闭）
    """
    from claw import LlmAgent
    from claw.tools.builtin import (
        web_search, web_fetch, bash,
        read_file, write_file, edit_file, list_files,
        message,
    )

    tools_cfg: dict[str, bool] = agent_cfg.get("tools", {})

    enabled_tools = []
    if tools_cfg.get("web_search", True):
        enabled_tools.append(web_search)
    if tools_cfg.get("web_fetch", True):
        enabled_tools.append(web_fetch)
    if tools_cfg.get("message", True):
        enabled_tools.append(message)
    if tools_cfg.get("bash", False):
        enabled_tools.append(bash)
    if tools_cfg.get("file_read", False):
        enabled_tools.append(read_file)
    if tools_cfg.get("file_write", False):
        enabled_tools.append(write_file)
    if tools_cfg.get("edit_file", False):
        enabled_tools.append(edit_file)
    if tools_cfg.get("list_files", False):
        enabled_tools.append(list_files)

    # ── Skills context（Level 1 摘要 + always skills 全文）────────────────────
    instruction = agent_cfg.get("instruction") or _load_system_prompt()

    try:
        from claw.skills import SkillsLoader
        loader = SkillsLoader(workspace=workspace)
        enabled_skills: list[str] = (skills_cfg or {}).get("active", [])
        skill_context = loader.build_instruction_context(enabled_skills or None)
        if skill_context:
            instruction = instruction + "\n\n" + skill_context
    except Exception as exc:
        logging.getLogger(__name__).debug("Skills loading skipped: %s", exc)

    instruction = instruction + "\n" + get_time_context()

    return LlmAgent(
        name=agent_cfg.get("name", "claw"),
        instruction=instruction,
        model=llm,
        tools=enabled_tools,
        max_iterations=max_iterations,
    )


def _load_yaml_config(config_path: str | None = None) -> dict[str, Any]:
    """加载 YAML 配置文件，返回原始字典。"""
    from pathlib import Path
    import yaml

    if config_path:
        path = Path(config_path)
    else:
        for candidate in [
            Path.cwd() / "tiny_adk.yaml",
            Path.cwd() / "tiny_adk.yml",
            Path.cwd() / "claw.yaml",
            Path.home() / ".claw.yaml",
        ]:
            if candidate.exists():
                path = candidate
                break
        else:
            return {}

    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data


def _register_channels(
    manager: "ChannelManager",
    channels_cfg: dict[str, Any],
    use_bus: bool,
) -> None:
    """
    根据 YAML channels 节配置，按需加载并注册渠道到 ChannelManager。

    支持的渠道：discord、telegram
    渠道缺少依赖（ImportError）时仅警告，不终止启动。
    """
    # ── Discord ──────────────────────────────────────────────────
    dc = channels_cfg.get("discord", {})
    if dc.get("enabled", False):
        token = os.environ.get("DISCORD_BOT_TOKEN") or dc.get("token", "")
        if not token:
            click.echo("⚠️  Discord: 未设置 token（跳过）")
        else:
            try:
                from claw.channels.discord import DiscordChannel
                manager.register(DiscordChannel(
                    token=token,
                    account_id=dc.get("account_id", "discord_bot"),
                    command_prefix=dc.get("command_prefix", "!"),
                    allowlist=dc.get("allowlist", ["*"]),
                    intents=dc.get("intents", 37377),
                    gateway_url=dc.get("gateway_url", "wss://gateway.discord.gg/?v=10&encoding=json"),
                ))
                click.echo("  ✓ Discord 渠道已加载")
            except ImportError as e:
                click.echo(f"  ✗ Discord: 缺少依赖（pip install websockets httpx）— {e}")

    # ── Telegram ─────────────────────────────────────────────────
    tg = channels_cfg.get("telegram", {})
    if tg.get("enabled", False):
        token = os.environ.get("TELEGRAM_BOT_TOKEN") or tg.get("token", "")
        if not token:
            click.echo("⚠️  Telegram: 未设置 token（跳过）")
        else:
            try:
                from claw.channels.telegram import TelegramChannel
                manager.register(TelegramChannel(
                    token=token,
                    account_id=tg.get("account_id", "telegram_bot"),
                    allowlist=tg.get("allowlist", ["*"]),
                ))
                click.echo("  ✓ Telegram 渠道已加载")
            except ImportError:
                click.echo("  ✗ Telegram: 缺少依赖（pip install python-telegram-bot>=20.0）")


_CHANNELS_CONFIG_EXAMPLE = """\
在 tiny_adk.yaml 中添加以下配置：

  # ===== Discord 渠道 =====
  channels:
    discord:
      enabled: true
      token: "Bot MTxxxxxx..."      # 或设置环境变量 DISCORD_BOT_TOKEN
      account_id: "claw_bot"
      command_prefix: "!"           # 触发前缀（或 @mention 触发）
      allowlist:
        - "*"                       # "*" 允许所有用户；或填具体 user_id

    telegram:
      enabled: false
      token: "123456:ABC-xyz..."    # 或设置环境变量 TELEGRAM_BOT_TOKEN
      account_id: "claw_bot"
      allowlist:
        - "*"

  # ===== 网关配置 =====
  gateway:
    host: "127.0.0.1"
    port: 18789
    mode: "bus"              # bus（推荐）或 callback
    send_tool_hints: true    # 是否向用户推送工具调用提示
    send_progress: false     # 是否向用户推送中间进度消息

  # ===== Agent 配置（可选，不填则使用 LLM 默认配置）=====
  agent:
    name: "tiny_claw"
    instruction: "你是一个强大的 AI 助手，用中文回复。"
"""


# ==================== 入口点 ====================

def main():
    create_cli()()


if __name__ == "__main__":
    main()
