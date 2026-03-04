"""
示例 01：Hook 系统基础用法

演示：
1. 注册各类生命周期钩子
2. 观察 hook 触发顺序
3. 使用 before_prompt_build 注入额外 system_prompt
4. 使用 before_tool_call 拦截工具调用
"""

import asyncio
import sys
import os

# 将 python-claw 加入路径
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from claw import (
    LlmAgent, SessionService, Config, get_config,
    HookRegistry, HookContext, ClawRunner, tool,
)


# ==================== 定义工具 ====================

@tool(description="获取指定城市的天气")
def get_weather(city: str) -> str:
    """
    Args:
        city: 城市名称
    """
    return f"{city} 今天晴天，25°C"


# ==================== 注册 Hooks ====================

hooks = HookRegistry()


@hooks.on("before_agent_start")
async def hook_before_start(ctx: HookContext, **kw):
    """agent 开始前打印日志"""
    print(f"\n[Hook] before_agent_start | session={ctx.session_id}")


@hooks.on("before_prompt_build")
def hook_inject_time(ctx: HookContext, **kw) -> str:
    """在 prompt 构建前注入当前时间（返回字符串会被注入到 system_prompt）"""
    from datetime import datetime
    injection = f"\n[系统注入] 当前时间: {datetime.now().strftime('%Y-%m-%d %H:%M')}"
    print(f"[Hook] before_prompt_build | 注入内容: {injection.strip()}")
    return injection


@hooks.on("before_tool_call")
async def hook_audit_tool(ctx: HookContext, **kw):
    """工具调用审计（不拦截，只打印）"""
    tool_name = ctx.get("tool_name", "unknown")
    tool_args = ctx.get("tool_args", {})
    print(f"[Hook] before_tool_call | tool={tool_name} args={tool_args}")
    # 返回 None 表示不拦截，继续正常执行


@hooks.on("after_tool_call")
def hook_log_tool_result(ctx: HookContext, **kw):
    """工具调用后打印结果"""
    tool_name = ctx.get("tool_name", "unknown")
    result = ctx.get("result", "")
    print(f"[Hook] after_tool_call  | tool={tool_name} result={result!r:.50s}")


@hooks.on("llm_output")
async def hook_log_output(ctx: HookContext, **kw):
    """LLM 输出后打印摘要"""
    content = ctx.get("content", "")
    preview = str(content)[:80] if content else ""
    print(f"[Hook] llm_output       | {preview!r}")


@hooks.on("agent_end")
async def hook_end(ctx: HookContext, **kw):
    """agent 结束时打印耗时"""
    duration = kw.get("duration", 0)
    print(f"[Hook] agent_end        | session={ctx.session_id} duration={duration:.2f}s\n")


# ==================== 主程序 ====================

async def main():
    # 从 tiny_adk.yaml 或环境变量加载配置创建 LLM
    config = get_config()
    llm = config.create_llm(model=config.llm.model or "gpt-4o-mini")

    # 创建 Agent
    agent = LlmAgent(
        name="weather_agent",
        instruction="你是一个天气助手，可以查询城市天气。用中文回复。",
        model=llm,
        tools=[get_weather],
    )

    # 创建 Runner（注入 hooks）
    session_service = SessionService()
    runner = ClawRunner(
        app_name="demo",
        agent=agent,
        session_service=session_service,
        hooks=hooks,
    )
    print(f"Runner: {runner}")
    print(f"已注册钩子: { {k: hooks.list_handlers(k) for k in ['before_agent_start', 'before_prompt_build', 'agent_end']} }")

    # 创建 session
    session = await session_service.create_session("demo", "user1", "session1")

    print("\n" + "="*50)
    print("发送消息：'北京今天天气怎么样？'")
    print("="*50)

    # 执行（观察 hook 触发）
    async for event in runner.run_async("user1", "session1", "北京今天天气怎么样？"):
        if hasattr(event, 'event_type'):
            from claw import EventType
            if event.event_type == EventType.MODEL_RESPONSE and not getattr(event, 'partial', False):
                print(f"\n[Agent 回复]: {event.content}\n")


if __name__ == "__main__":
    asyncio.run(main())
