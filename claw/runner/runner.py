"""
claw/runner/runner.py - ClawRunner（完整版）

集成所有 Phase 1 + Phase 2 能力，对应 OpenClaw runEmbeddedPiAgent：

  Phase 1  Session Lane      同 session 请求串行排队
  Phase 1  重试循环          最多 MAX_RUN_LOOP_ITERATIONS 次
  Phase 1  HookRegistry      26 个生命周期钩子（Phase 1 实现 10 个）
  Phase 2  AuthProfileStore  多 API Key 轮换 + cooldown
  Phase 2  SessionCompactor  上下文超长时自动压缩
  Phase 2  ToolPolicy        工具 allow/deny 过滤管道
  Phase 2  PluginRegistry    插件贡献工具注入 agent
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import AsyncIterator, Optional

from tiny_adk import Agent, Config, get_config, Event, EventType, BaseLlm, Session, SessionService, InvocationContext
from claw.subagent.registry import current_session_id as _current_session_id
from claw.hooks.registry import HookRegistry
from .errors import (
    AuthError,
    ContextTooLongError,
    MaxRetriesExceededError,
    RateLimitError,
)

# 可选依赖（Phase 2）
try:
    from claw.auth.profile import AuthProfileStore
except ImportError:
    AuthProfileStore = None  # type: ignore

try:
    from claw.compaction.compactor import SessionCompactor
except ImportError:
    SessionCompactor = None  # type: ignore

try:
    from claw.tool_policy.policy import ToolPolicy, apply_policy_pipeline
except ImportError:
    ToolPolicy = None  # type: ignore
    apply_policy_pipeline = None  # type: ignore

try:
    from claw.plugins.registry import PluginRegistry
except ImportError:
    PluginRegistry = None  # type: ignore

try:
    from tiny_adk import BaseMemoryService
    MEMORY_AVAILABLE = True
except ImportError:
    MEMORY_AVAILABLE = False

logger = logging.getLogger(__name__)

MAX_RUN_LOOP_ITERATIONS = 160
MAX_COMPACTION_RETRIES = 3
RATE_LIMIT_BASE_BACKOFF = 30.0


class ClawRunner:
    """
    增强版 Runner（Phase 1 + Phase 2 全集成）。

    用法（基础）：
        runner = ClawRunner(app_name, agent, session_service)

    用法（生产级）：
        runner = ClawRunner(
            app_name="my_app",
            agent=agent,
            session_service=SQLiteSessionService("sessions.db"),
            hooks=hooks,
            auth_profiles=AuthProfileStore([
                AuthProfile(api_key="key-1"),
                AuthProfile(api_key="key-2"),
            ]),
            compactor=SessionCompactor(strategy="summarize"),
            tool_policies=[
                ToolPolicy.deny_list("exec"),   # 禁止执行 shell
            ],
            plugins=plugin_registry,
        )
    """

    def __init__(
        self,
        app_name: str,
        agent: Agent,
        session_service: SessionService,
        hooks: Optional[HookRegistry] = None,
        memory_service: Optional[object] = None,
        config: Optional[Config] = None,
        # Phase 2
        auth_profiles: Optional[AuthProfileStore] = None,
        compactor: Optional[SessionCompactor] = None,
        tool_policies: Optional[list[ToolPolicy]] = None,
        plugins: Optional[PluginRegistry] = None,
    ) -> None:
        self.app_name = app_name
        self.agent = agent
        self.session_service = session_service
        self.hooks = hooks or HookRegistry()
        self.memory_service = memory_service
        self._config = config or get_config()
        self._auth_profiles = auth_profiles
        self._compactor = compactor
        self._tool_policies = tool_policies or []
        self._plugins = plugins

        # 注入插件工具到 agent（仅当 agent 支持时）
        if plugins and hasattr(agent, "tools"):
            agent.tools = list(agent.tools) + plugins.get_tools()

        # Session Lane：每个 session_id 独立一把锁
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._locks_mutex = asyncio.Lock()

    # ==================== Session Lane ====================

    async def _get_session_lock(self, session_id: str) -> asyncio.Lock:
        async with self._locks_mutex:
            if session_id not in self._session_locks:
                self._session_locks[session_id] = asyncio.Lock()
            return self._session_locks[session_id]

    # ==================== 主入口 ====================

    async def run_async(
        self,
        user_id: str,
        session_id: str,
        message: str,
        trace_id: Optional[str] = None,
        stream: bool = True,
    ) -> AsyncIterator[Event]:
        """异步执行，同 session 串行，跨 session 并发。"""
        lock = await self._get_session_lock(session_id)
        async with lock:
            async for event in self._execute(user_id, session_id, message, trace_id, stream):
                yield event

    async def _execute(
        self,
        user_id: str,
        session_id: str,
        message: str,
        trace_id: Optional[str] = None,
        stream: bool = True,
    ) -> AsyncIterator[Event]:
        """带钩子和重试的核心执行，对应 OpenClaw runEmbeddedPiAgent。"""
        agent = self.agent
        inv_id = str(uuid.uuid4())
        ctx = InvocationContext(invocation_id=inv_id, trace_id=trace_id, agent=agent, user_message=message)

        logger.info(f"[Runner] START app={self.app_name} inv={inv_id[:8]} session={session_id}")
        # 让 SpawnAgentTool 能通过 ContextVar 获取当前 session_id
        _cv_token = _current_session_id.set(session_id)

        # 钩子：agent 启动前（返回值可短路 LLM 调用）
        results = await self.hooks.emit("before_agent_start", session_id=session_id, agent_name=agent.name)
        if results:
            yield Event(event_type=EventType.MODEL_RESPONSE, content=str(results[0]), author=agent.name)
            return

        try:
            ctx.session = await self.session_service.get_session(self.app_name, user_id, session_id)
            if ctx.session is None:
                raise ValueError(f"Session not found: {session_id}")

            await self.session_service.append_event(
                ctx.session, Event(event_type=EventType.USER_MESSAGE, content=message)
            )

            # 解析 LLM（仅 LlmAgent；编排型 Agent 不需要顶层 LLM）
            is_llm_agent = hasattr(agent, 'flow') and agent.flow is not None
            llm = await self._resolve_llm(session_id, agent) if is_llm_agent else None

            # 注入 Memory 上下文
            if MEMORY_AVAILABLE and self.memory_service and hasattr(agent, "flow"):
                flow = agent.flow
                if hasattr(flow, "set_memory_context"):
                    flow.set_memory_context(
                        memory_service=self.memory_service,
                        app_name=self.app_name,
                        user_id=user_id,
                        session_id=session_id,
                        user_query=message,
                    )

            # 应用工具策略管道
            if self._tool_policies and apply_policy_pipeline and hasattr(agent, "tools"):
                agent.tools = apply_policy_pipeline(agent.tools, self._tool_policies)

            # 核心重试循环
            async for event in self._run_with_retry(ctx.session, agent, llm, session_id, stream):
                if not getattr(event, "partial", False):
                    await self.session_service.append_event(ctx.session, event)
                yield event

            await self.hooks.emit(
                "agent_end",
                session_id=session_id,
                agent_name=agent.name,
                duration=time.time() - ctx.start_time,
            )
            logger.info(f"[Runner] OK inv={inv_id[:8]} t={time.time()-ctx.start_time:.2f}s")

        except Exception as e:
            logger.error(f"[Runner] FAIL inv={inv_id[:8]} error={e}", exc_info=True)
            yield Event(event_type=EventType.ERROR, content={"error": str(e), "inv": inv_id})
        finally:
            _current_session_id.reset(_cv_token)

    # ==================== 重试循环 ====================

    async def _run_with_retry(
        self,
        session: Session,
        agent: Agent,
        llm: BaseLlm,
        session_id: str,
        stream: bool,
    ) -> AsyncIterator[Event]:
        """
        主重试循环，对应 OpenClaw run.ts:676 while(true)。
        处理三类可恢复错误：ContextTooLong / RateLimit / Auth。
        """
        compaction_count = 0

        for iteration in range(1, MAX_RUN_LOOP_ITERATIONS + 1):
            logger.debug(f"[Runner] iter={iteration} session={session_id}")

            # 钩子：prompt 构建前（返回值可注入 system_prompt）
            await self.hooks.emit("before_prompt_build", session_id=session_id, agent_name=agent.name)

            try:
                async for event in self._attempt(agent, session, llm, stream):
                    if event.event_type == EventType.MODEL_RESPONSE and not getattr(event, "partial", False):
                        await self.hooks.emit(
                            "llm_output",
                            session_id=session_id,
                            agent_name=agent.name,
                            content=event.content,
                        )
                    yield event
                return  # 正常完成

            except ContextTooLongError as e:
                if compaction_count >= MAX_COMPACTION_RETRIES:
                    raise MaxRetriesExceededError(iteration) from e
                logger.warning(f"[Runner] Context overflow, compacting (#{compaction_count+1})")
                await self._compact(session, llm)
                compaction_count += 1

            except RateLimitError as e:
                backoff = e.retry_after_seconds * (2 ** min(iteration - 1, 4))
                logger.warning(f"[Runner] Rate limited, sleeping {backoff:.0f}s")
                # 同时尝试切换 auth profile
                if self._auth_profiles:
                    self._auth_profiles.advance(cooldown_seconds=backoff)
                    self._auth_profiles.apply_to_llm(llm)
                await asyncio.sleep(backoff)

            except AuthError:
                if self._auth_profiles:
                    next_profile = self._auth_profiles.advance()
                    if next_profile:
                        self._auth_profiles.apply_to_llm(llm)
                        logger.warning(f"[Runner] Auth rotated → {next_profile}")
                        continue
                raise  # 无可用 profile，直接抛出

        raise MaxRetriesExceededError(MAX_RUN_LOOP_ITERATIONS)

    async def _attempt(self, agent: Agent, session: Session, llm: Optional[BaseLlm], stream: bool) -> AsyncIterator[Event]:
        """
        单次执行。
        - LlmAgent：通过 flow 执行（保留 stream 控制权）
        - 编排型 Agent（Sequential/Loop）：直接调用 run_async，流式由子 agent 自行决定
        """
        if hasattr(agent, 'flow') and agent.flow is not None:
            async for event in agent.flow.run_async(agent, session, llm, stream=stream):
                yield event
        else:
            async for event in agent.run_async(session, llm):
                yield event

    # ==================== 辅助 ====================

    async def _resolve_llm(self, session_id: str, agent: Agent) -> BaseLlm:
        """
        解析 LLM 实例。
        钩子 before_model_resolve 可返回 (model_name, provider) 覆盖默认值。
        对应 OpenClaw resolveModel + before_model_resolve hook。
        """
        await self.hooks.emit("before_model_resolve", session_id=session_id, agent_name=agent.name)

        llm = agent.llm or self._create_llm(agent)

        # 应用当前 auth profile（如有）
        if self._auth_profiles:
            self._auth_profiles.apply_to_llm(llm)

        return llm

    async def _compact(self, session: Session, llm: BaseLlm) -> None:
        """委托给 SessionCompactor 执行压缩，没有配置时降级为截断。"""
        if self._compactor:
            await self._compactor.compact(session, llm)
        else:
            # 内置 fallback：保留最近 30 条
            if len(session.events) > 30:
                session.events = session.events[-30:]
                logger.info(f"[Runner] Fallback truncate: kept 30 events for {session.session_id}")

    def _create_llm(self, agent: Agent) -> BaseLlm:
        if not self._config.llm.api_base:
            raise ValueError("未配置 LLM API，请在 tiny_adk.yaml 设置 llm.api_base 或直接传入 LLM 实例")
        model = agent.get_model_name() if hasattr(agent, "get_model_name") else None
        model = model if model and model != "unknown" else None
        return self._config.create_llm(model=model)

    # ==================== 便利方法 ====================

    async def run_debug(self, message: str, user_id: str = "debug", session_id: str = "debug") -> list[Event]:
        """调试用：自动创建 session 并收集所有事件。"""
        if not await self.session_service.get_session(self.app_name, user_id, session_id):
            await self.session_service.create_session(self.app_name, user_id, session_id)
        return [e async for e in self.run_async(user_id, session_id, message)]

    def __repr__(self) -> str:
        extras = []
        if self._auth_profiles:
            extras.append(f"auth={self._auth_profiles}")
        if self._compactor:
            extras.append(f"compactor={self._compactor.strategy}")
        if self._tool_policies:
            extras.append(f"policies={len(self._tool_policies)}")
        if self._plugins:
            extras.append(f"plugins={self._plugins}")
        extra = f" [{', '.join(extras)}]" if extras else ""
        return f"ClawRunner(app={self.app_name!r}, agent={self.agent.name!r}{extra})"
