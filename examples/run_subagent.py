"""
examples/run_subagent.py - 子代理 + 内置工具演示

展示两个场景：
  1. 宿主 Agent 通过 spawn_agent 工具委托子代理处理子任务
  2. 带内置工具（bash + 文件 + 搜索）的编码 Agent

运行：
    export TINY_ADK_API_BASE=https://api.openai.com/v1
    export TINY_ADK_API_KEY=sk-xxx
    export TINY_ADK_MODEL=gpt-4o-mini

    python examples/run_subagent.py subagent   # 子代理委托示例
    python examples/run_subagent.py coder      # 内置工具编码 Agent
"""

import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


# ── Demo 1：子代理委托 ─────────────────────────────────────────────────────────

async def run_subagent_demo():
    from claw import (
        LlmAgent, SessionService, ClawRunner, EventType,
        SubagentRegistry,
    )

    cfg = _get_config()
    llm = cfg.create_llm()
    svc = SessionService()

    # 专家子代理
    math_agent = LlmAgent(
        name="math_expert",
        description="数学计算专家，处理所有数学和统计问题",
        instruction=(
            "你是数学专家。接到任务后直接给出计算结果和简要解释，"
            "不要废话，3句以内。"
        ),
        model=llm,
        max_tokens=300,
    )
    research_agent = LlmAgent(
        name="researcher",
        description="信息研究专家，负责背景调查和事实核查",
        instruction=(
            "你是研究员。用简洁的要点回答问题，控制在5句以内。"
        ),
        model=llm,
        max_tokens=400,
    )

    # 注册表
    registry = SubagentRegistry(svc)
    registry.register(math_agent, research_agent)
    spawn_tool = registry.make_spawn_tool()

    # 宿主 Agent - 有 spawn_agent 工具
    host = LlmAgent(
        name="coordinator",
        instruction=(
            "你是一个协调者，擅长将复杂任务分配给专家子代理。\n"
            "遇到数学问题时，使用 spawn_agent 委托给 math_expert。\n"
            "遇到需要研究的问题时，委托给 researcher。\n"
            "综合各子代理的结果给出最终回复，用中文。"
        ),
        model=llm,
        tools=[spawn_tool],
        max_iterations=6,
        max_tokens=600,
    )

    runner = ClawRunner("demo", host, svc)
    await svc.create_session("demo", "user", "sub-demo")

    print("=== 子代理委托演示 ===")
    questions = [
        "请帮我计算 2^32 是多少，同时告诉我 Python 是什么年份发明的？",
    ]
    for q in questions:
        print(f"\n用户: {q}")
        print("─" * 40)
        async for event in runner.run_async("user", "sub-demo", q):
            if event.event_type == EventType.TOOL_CALL:
                args = event.content or {}
                print(f"\n  [委托] → {args.get('name')}({args.get('arguments', {})})")
            elif event.event_type == EventType.TOOL_RESPONSE:
                result = (event.content or {}).get('result', '')
                tool_name = (event.content or {}).get('name', '')
                if tool_name == 'spawn_agent':
                    print(f"  [子代理返回] {result[:200]}")
            elif event.event_type == EventType.MODEL_RESPONSE and not event.partial:
                print(f"\n协调者: {event.content}")
            elif event.event_type == EventType.MODEL_RESPONSE_DELTA:
                pass  # 流式 delta 不打印，等最终结果


# ── Demo 2：内置工具编码 Agent ──────────────────────────────────────────────────

async def run_coder_demo():
    from claw import (
        LlmAgent, SessionService, ClawRunner, EventType,
        read_file, write_file, edit_file, list_files, bash,
    )

    cfg = _get_config()
    llm = cfg.create_llm()
    svc = SessionService()

    coder = LlmAgent(
        name="coder",
        instruction=(
            "你是一个编程助手。你可以读写文件、执行 bash 命令、列出目录。\n"
            "遇到编程任务时，先思考，再用工具完成，最后总结结果。\n"
            "用中文回复，代码用英文。"
        ),
        model=llm,
        tools=[read_file, write_file, edit_file, list_files, bash],
        max_iterations=8,
        max_tokens=800,
    )

    runner = ClawRunner("demo", coder, svc)
    await svc.create_session("demo", "user", "coder-demo")

    print("\n=== 内置工具编码 Agent ===")
    tasks = [
        "帮我写一个 Python 脚本 hello.py，打印 'Hello, Claw!'，然后执行它。",
        "列出当前目录下有哪些文件？",
    ]
    for task in tasks:
        print(f"\n用户: {task}")
        print("─" * 40)
        async for event in runner.run_async("user", "coder-demo", task):
            if event.event_type == EventType.TOOL_CALL:
                args = event.content or {}
                tool_args = args.get('arguments', {})
                print(f"\n  [工具] {args.get('name')}({_fmt_args(tool_args)})")
            elif event.event_type == EventType.TOOL_RESPONSE:
                result = str((event.content or {}).get('result', ''))
                print(f"  [结果] {result[:300]}")
            elif event.event_type == EventType.MODEL_RESPONSE and not event.partial:
                print(f"\nAgent: {event.content}")


def _fmt_args(args: dict) -> str:
    """格式化工具参数，截断过长内容。"""
    parts = []
    for k, v in args.items():
        v_str = str(v)
        if len(v_str) > 60:
            v_str = v_str[:60] + "..."
        parts.append(f"{k}={v_str!r}")
    return ", ".join(parts)


def _get_config():
    from claw import get_config
    import sys
    cfg = get_config()
    if not cfg.llm.api_base:
        print("错误：请设置环境变量：", file=sys.stderr)
        print("  export TINY_ADK_API_BASE=https://api.openai.com/v1", file=sys.stderr)
        print("  export TINY_ADK_API_KEY=sk-xxx", file=sys.stderr)
        print("  export TINY_ADK_MODEL=gpt-4o-mini", file=sys.stderr)
        sys.exit(1)
    return cfg


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "subagent"
    if mode == "coder":
        asyncio.run(run_coder_demo())
    else:
        asyncio.run(run_subagent_demo())
