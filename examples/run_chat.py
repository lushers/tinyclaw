"""
examples/run_chat.py - 最小可运行 Chat 示例

使用前配置（三种方式任选其一）：

方式 1：环境变量
    export TINY_ADK_API_KEY=sk-xxx
    export TINY_ADK_API_BASE=https://api.openai.com/v1
    export TINY_ADK_MODEL=gpt-4o-mini
    python examples/run_chat.py

方式 2：在项目根放 tiny_adk.yaml
    llm:
      api_base: https://api.openai.com/v1
      api_key: sk-xxx
      model: gpt-4o-mini

方式 3：直接传入（修改下面 DIRECT_CONFIG）
"""

import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

# ── 直接配置（优先级最低，方式3） ─────────────────────
DIRECT_CONFIG = {
    "api_base": "",        # 填入则覆盖环境变量
    "api_key": "",
    "model": "",
}


async def run_simple_chat():
    """最简单的 chat：无工具、无 hooks。"""
    from claw import LlmAgent, OpenAILlm, SessionService, ClawRunner, EventType

    llm = _build_llm()
    agent = LlmAgent(
        name="assistant",
        instruction="你是一个简洁的助手，用中文回复，每次回复不超过3句话。",
        model=llm,
        max_tokens=500,
    )
    session_service = SessionService()
    runner = ClawRunner("demo", agent, session_service)

    session_id = "chat-demo"
    await session_service.create_session("demo", "user", session_id)

    print("=== 简单 Chat（流式）===")
    questions = ["你好！", "1+1等于几？", "给我讲个笑话。"]
    for q in questions:
        print(f"\n用户: {q}")
        print("助手: ", end="", flush=True)
        async for event in runner.run_async("user", session_id, q, stream=True):
            if event.event_type == EventType.MODEL_RESPONSE_DELTA:
                print(event.content or "", end="", flush=True)
            elif event.event_type == EventType.MODEL_RESPONSE and not event.partial:
                if not True:  # stream=True 时 delta 已打印，这里不重复
                    print(event.content or "")
        print()


async def run_tool_agent():
    """带工具的 Agent：calculator + weather。"""
    from claw import LlmAgent, OpenAILlm, SessionService, ClawRunner, EventType, tool

    @tool(description="计算数学表达式，返回结果")
    def calculate(expression: str) -> str:
        """
        Args:
            expression: 数学表达式，如 '2 + 3 * 4'
        """
        try:
            result = eval(expression, {"__builtins__": {}}, {})
            return f"计算结果：{expression} = {result}"
        except Exception as e:
            return f"计算错误：{e}"

    @tool(description="查询城市实时天气（模拟）")
    def get_weather(city: str) -> str:
        """
        Args:
            city: 城市名称，如 '北京'
        """
        weather_data = {
            "北京": "晴，25°C，微风",
            "上海": "多云，28°C，东南风",
            "深圳": "阵雨，30°C，南风",
        }
        return weather_data.get(city, f"{city}：晴，22°C，无风")

    llm = _build_llm()
    agent = LlmAgent(
        name="smart_assistant",
        instruction="你是一个智能助手，可以计算数学和查询天气。遇到计算问题使用calculate工具，遇到天气问题使用get_weather工具。用中文回复。",
        model=llm,
        tools=[calculate, get_weather],
        max_iterations=5,
        max_tokens=800,
    )
    session_service = SessionService()
    runner = ClawRunner("demo", agent, session_service)

    await session_service.create_session("demo", "user", "tool-demo")

    print("\n=== 工具调用 Agent ===")
    questions = [
        "北京和上海今天天气怎么样？",
        "计算 (123 + 456) * 789 等于多少？",
        "深圳今天适合出门吗？同时帮我算一下 2^10。",
    ]
    for q in questions:
        print(f"\n用户: {q}")
        print("助手: ", end="", flush=True)
        async for event in runner.run_async("user", "tool-demo", q):
            if event.event_type == EventType.MODEL_RESPONSE_DELTA:
                print(event.content or "", end="", flush=True)
            elif event.event_type == EventType.TOOL_CALL:
                args = event.content or {}
                print(f"\n  [工具调用] {args.get('name', '?')}({args.get('arguments', {})})", flush=True)
                print("  [等待结果...]", end="", flush=True)
            elif event.event_type == EventType.TOOL_RESPONSE:
                result = (event.content or {}).get('result', '')
                print(f"\n  [工具结果] {result}", flush=True)
                print("助手: ", end="", flush=True)
        print()


async def run_hook_agent():
    """带 Hook 的 Agent：观察生命周期。"""
    from claw import LlmAgent, SessionService, ClawRunner, HookRegistry, HookContext, EventType
    import time

    hooks = HookRegistry()
    stats = {"calls": 0, "total_ms": 0.0, "start_time": 0.0}

    @hooks.on("before_agent_start")
    def on_start(ctx: HookContext, **kw):
        stats["start_time"] = time.time()
        stats["calls"] += 1
        print(f"  [Hook] 开始执行 #{stats['calls']} session={ctx.session_id}")

    @hooks.on("before_prompt_build")
    def inject_date(ctx: HookContext, **kw):
        from datetime import date
        return f"今天是 {date.today().strftime('%Y年%m月%d日')}。"  # 注入到 system prompt

    @hooks.on("agent_end")
    async def on_end(ctx: HookContext, **kw):
        elapsed_ms = (time.time() - stats["start_time"]) * 1000
        stats["total_ms"] += elapsed_ms
        print(f"  [Hook] 结束 耗时={elapsed_ms:.0f}ms | 总调用={stats['calls']}次")

    llm = _build_llm()
    agent = LlmAgent(
        name="hook_agent",
        instruction="你是一个助手。用中文简洁回复。",
        model=llm,
        max_tokens=300,
    )
    session_service = SessionService()
    runner = ClawRunner("demo", agent, session_service, hooks=hooks)
    await session_service.create_session("demo", "user", "hook-demo")

    print("\n=== Hook 生命周期观察 ===")
    for q in ["今天星期几？", "明天的日期是什么？"]:
        print(f"\n用户: {q}")
        print("助手: ", end="", flush=True)
        async for event in runner.run_async("user", "hook-demo", q):
            if event.event_type == EventType.MODEL_RESPONSE and not event.partial:
                print(event.content or "")


async def run_multi_agent():
    """多 Agent 协作：路由 + 跳转。"""
    from claw import LlmAgent, SequentialAgent, SessionService, ClawRunner, EventType

    llm = _build_llm()
    # 启用 thinking 显示来调试
    llm.show_thinking = True

    # 专家 Agent
    math_agent = LlmAgent(
        name="math_expert",
        description="数学计算专家，处理所有数学计算问题",
        instruction="你是数学专家，只处理数学计算问题，用中文简洁回答计算结果。",
        model=llm,
        max_tokens=2000,  # 增加 token 限制，避免被截断
    )
    writer_agent = LlmAgent(
        name="writer",
        description="文字创作专家，处理写作、创意类问题",
        instruction="你是写作专家，只处理写作、创意类问题，用中文简洁创作。",
        model=llm,
        max_tokens=2000,  # 增加 token 限制，避免被截断
    )

    # 顺序执行（先 math 后 writer）
    pipeline = SequentialAgent(
        name="pipeline",
        sub_agents=[math_agent, writer_agent],
    )

    session_service = SessionService()
    runner = ClawRunner("demo", pipeline, session_service)
    await session_service.create_session("demo", "user", "multi-demo")

    print("\n=== 顺序 Agent 流水线 ===")
    print("用户: 先算 99*99，再用结果写一句诗。")
    print()
    async for event in runner.run_async("user", "multi-demo", "先算 99*99，再用结果写一句诗。"):
        if event.event_type == EventType.MODEL_RESPONSE and not event.partial:
            author = getattr(event, 'author', 'unknown')
            print(f"[{author}]: {event.content}")


def _build_llm():
    """从配置/环境变量/直接配置创建 LLM 实例。"""
    from claw import OpenAILlm, get_config

    # 方式3：直接传入（覆盖其他配置）
    if DIRECT_CONFIG.get("api_key"):
        return OpenAILlm(
            model=DIRECT_CONFIG["model"] or "gpt-4o-mini",
            api_key=DIRECT_CONFIG["api_key"],
            api_base=DIRECT_CONFIG["api_base"] or "https://api.openai.com/v1",
        )

    # 方式1/2：从配置文件或环境变量
    cfg = get_config()
    if not cfg.llm.api_base:
        print("错误：未找到 LLM 配置。请设置环境变量或创建 tiny_adk.yaml", file=sys.stderr)
        print("  export TINY_ADK_API_BASE=https://api.openai.com/v1", file=sys.stderr)
        print("  export TINY_ADK_API_KEY=sk-xxx", file=sys.stderr)
        print("  export TINY_ADK_MODEL=gpt-4o-mini", file=sys.stderr)
        sys.exit(1)
    return cfg.create_llm()


async def main():
    """运行所有示例（Ctrl+C 跳过单个示例）。"""
    demos = [
        ("简单 Chat", run_simple_chat),
        ("工具调用 Agent", run_tool_agent),
        ("Hook 生命周期", run_hook_agent),
        ("多 Agent 流水线", run_multi_agent),
    ]
    for name, demo in demos:
        print(f"\n{'='*50}")
        print(f"  Demo: {name}")
        print(f"{'='*50}")
        try:
            await demo()
        except KeyboardInterrupt:
            print(f"\n跳过 {name}")
        except Exception as e:
            print(f"\n[错误] {name}: {e}")
            import traceback
            traceback.print_exc()


if __name__ == "__main__":
    # 选择运行指定示例：python run_chat.py chat / tool / hook / multi
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    demos_map = {
        #"chat": run_simple_chat,
        #"tool": run_tool_agent,
        #"hook": run_hook_agent,
        "multi": run_multi_agent,
        #"all": main,
    }
    fn = demos_map.get(mode, main)
    asyncio.run(fn())
