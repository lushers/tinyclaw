"""
示例 02：Session Lane 并发控制

演示：
1. 同一 session 的并发请求自动串行化
2. 不同 session 的请求并发执行（互不影响）

这直接对应 OpenClaw 的 enqueueSession 机制。
"""

import asyncio
import sys
import os
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from claw import (
    LlmAgent, OpenAILlm, SessionService, get_config,
    HookRegistry, HookContext, ClawRunner,
)


async def main():
    config = get_config()
    llm = config.create_llm(model=config.llm.model or "gpt-4o-mini")

    agent = LlmAgent(
        name="assistant",
        instruction="你是一个简洁的助手，每次回复不超过 2 句话。",
        model=llm,
    )

    session_service = SessionService()
    hooks = HookRegistry()

    # 记录实际执行顺序
    execution_log: list[str] = []

    @hooks.on("before_agent_start")
    def log_start(ctx: HookContext, **kw):
        execution_log.append(f"START session={ctx.session_id} t={time.time():.2f}")
        print(f"▶ 开始执行 session={ctx.session_id}")

    @hooks.on("agent_end")
    def log_end(ctx: HookContext, **kw):
        execution_log.append(f"END   session={ctx.session_id} t={time.time():.2f}")
        print(f"◀ 结束执行 session={ctx.session_id}")

    runner = ClawRunner(
        app_name="demo",
        agent=agent,
        session_service=session_service,
        hooks=hooks,
    )

    # 创建两个 session
    await session_service.create_session("demo", "u1", "session_A")
    await session_service.create_session("demo", "u1", "session_B")

    print("\n" + "="*60)
    print("测试 1：同一 session 的 3 个并发请求（应串行执行）")
    print("="*60)

    # 同 session 并发 3 个请求
    tasks = [
        runner.run_async("u1", "session_A", f"请求 {i}：用一句话介绍数字 {i}")
        for i in range(1, 4)
    ]

    # 收集结果（并发发起，但 session_A 内部串行）
    async def collect(gen):
        events = []
        async for e in gen:
            events.append(e)
        return events

    t0 = time.time()
    results = await asyncio.gather(*[collect(t) for t in tasks])
    elapsed = time.time() - t0

    print(f"\n同 session 3 个请求总耗时: {elapsed:.2f}s")
    print("执行日志（按时间顺序，session_A 应串行）：")
    for log in execution_log:
        print(f"  {log}")

    # 清空日志
    execution_log.clear()

    print("\n" + "="*60)
    print("测试 2：不同 session 的并发请求（应并发执行）")
    print("="*60)

    # 不同 session 并发（互不阻塞）
    t0 = time.time()
    results = await asyncio.gather(
        collect(runner.run_async("u1", "session_A", "用一句话介绍 Python")),
        collect(runner.run_async("u1", "session_B", "用一句话介绍 JavaScript")),
    )
    elapsed = time.time() - t0

    print(f"\n不同 session 2 个请求总耗时: {elapsed:.2f}s（应接近单次耗时）")
    print("执行日志（session_A 和 session_B 应交叉）：")
    for log in execution_log:
        print(f"  {log}")


if __name__ == "__main__":
    asyncio.run(main())
