#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Discord Bot 示例 — 展示两种运行模式

模式 1（回调模式，原有）：
    简单用法，适合单渠道、无需总线解耦的场景。

模式 2（总线模式，借鉴 nanobot，推荐多渠道场景）：
    MessageBus + ChannelManager 解耦，支持 typing indicator、
    ACL 白名单、进度消息过滤、出站消息统一路由。
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from claw import (
    LlmAgent, ClawRunner, SQLiteSessionService,
    Router, Dispatcher, get_config,
    web_search, bash, read_file, write_file,
    # v2 新增
    MessageBus, ChannelManager,
)
from claw.channels.discord import DiscordChannel
from claw.gateway import Gateway

# ── 配置 ──────────────────────────────────────────────────────────
BOT_TOKEN = os.environ.get("DISCORD_BOT_TOKEN", "")
cfg = get_config()
llm = cfg.create_llm()

# ── Agent & Runner ────────────────────────────────────────────────
agent = LlmAgent(
    name="claw_bot",
    instruction=(
        "你是一个强大的 AI 助手。\n"
        "你可以搜索网页、执行 shell 命令、读写文件。\n"
        "用中文回复，代码用英文。"
    ),
    model=llm,
    tools=[web_search, bash, read_file, write_file],
    max_iterations=8,
    max_tokens=1000,
)

svc = SQLiteSessionService("sessions.db")
runner = ClawRunner("discord_bot", agent, svc)
router = Router(default_runner=runner)


# ================================================================
# 模式 1：回调模式（原有，简单场景）
# ================================================================

async def run_callback_mode():
    """回调模式：直接 listen + dispatch，无 MessageBus。"""
    dispatcher = Dispatcher(router, svc, send_typing=True)

    channel = DiscordChannel(
        token=BOT_TOKEN,
        account_id="claw_bot",
        command_prefix="!",
        allowlist=["*"],     # 允许所有用户
    )

    gw = Gateway(dispatcher=dispatcher)
    gw.add_channel(channel)

    print("[回调模式] Discord Bot 启动中...")
    await gw.run(host="127.0.0.1", port=18789)


# ================================================================
# 模式 2：总线模式（推荐，多渠道 / 解耦场景）
# ================================================================

async def run_bus_mode():
    """
    总线模式（借鉴 nanobot）：
      渠道 → bus.inbound → Dispatcher → bus.outbound → ChannelManager → 渠道

    优势：
      - 渠道和 Agent 完全解耦
      - ChannelManager 统一管理出站消息（可过滤进度消息）
      - 多渠道共享同一 Dispatcher
    """
    bus = MessageBus()
    dispatcher = Dispatcher(router, svc, send_typing=True)

    manager = ChannelManager(
        bus,
        send_tool_hints=True,   # 向用户显示工具调用提示
        send_progress=False,    # 不显示中间进度消息
    )
    manager.register(DiscordChannel(
        token=BOT_TOKEN,
        account_id="claw_bot",
        command_prefix="!",
        allowlist=["*"],
    ))
    # 可继续注册其他渠道：
    # manager.register(TelegramChannel(token="...", allowlist=["*"]))

    gw = Gateway(dispatcher=dispatcher, channel_manager=manager, bus=bus)

    print("[总线模式] Discord Bot 启动中...")
    await gw.run(host="127.0.0.1", port=18789)


if __name__ == "__main__":
    mode = os.environ.get("BOT_MODE", "bus")
    if mode == "callback":
        asyncio.run(run_callback_mode())
    else:
        asyncio.run(run_bus_mode())
