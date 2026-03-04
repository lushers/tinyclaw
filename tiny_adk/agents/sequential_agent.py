"""SequentialAgent - 顺序执行子 Agent（编排器）"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, AsyncGenerator

from typing_extensions import override

from .base_agent import BaseAgent

if TYPE_CHECKING:
    from ..events import Event
    from ..session import Session

logger = logging.getLogger(__name__)


class SequentialAgent(BaseAgent):
    """
    顺序执行 Agent - 按顺序运行所有子 Agent，前一个 Agent 的输出作为下一个 Agent 的输入
    
    这是一个编排器（shell agent），它本身不调用 LLM，
    只是按顺序执行子 Agent，形成流水线处理。
    
    流水线机制：
    - 第一个 Agent 接收原始用户消息
    - 后续每个 Agent 接收前一个 Agent 的最后一个 MODEL_RESPONSE 内容作为输入
    - 如果 Agent 没有输出，则继续传递上一个输入（容错）
    
    设计原则：
    - 组合优于继承：通过组合子 Agent 来工作
    - 单一职责：只负责编排子 Agent 的执行顺序和数据流
    - 避免不必要的复杂性：不继承 LlmAgent 的 LLM 相关属性
    
    适用场景：
    - 流水线处理：分析 → 生成 → 审核
    - 多阶段任务：规划 → 执行 → 总结
    
    Example:
        pipeline = SequentialAgent(
            name="pipeline",
            sub_agents=[
                LlmAgent(name="analyzer", instruction="分析需求"),
                LlmAgent(name="generator", instruction="生成方案"),
                LlmAgent(name="reviewer", instruction="审核结果"),
            ]
        )
    """
    
    @override
    async def _run_async_impl(
        self,
        session: 'Session',
        llm: Any = None,
    ) -> AsyncGenerator['Event', None]:
        """顺序执行所有子 Agent，形成流水线"""
        if not self.sub_agents:
            logger.warning(f"[{self.name}] No sub_agents to run")
            return
        
        logger.info(f"[{self.name}] Starting sequential execution of {len(self.sub_agents)} agents")
        
        # 获取原始用户消息（仅用于第一个 agent）
        original_input = self._get_last_user_message(session)
        
        # last_output 记录上一个 agent 的实际输出（不是原始输入）
        last_output = None
        
        for i, sub_agent in enumerate(self.sub_agents):
            logger.info(f"[{self.name}] Running {i+1}/{len(self.sub_agents)}: {sub_agent.name}")
            
            # 如果不是第一个 agent，需要传递前一个 agent 的输出
            if i > 0:
                from ..events import Event, EventType
                import time
                
                # 如果前一个 agent 没有产生有效输出，传递错误信息
                if last_output is None:
                    last_output = f"[错误: {self.sub_agents[i-1].name} 没有产生输出]"
                
                # 创建传递消息事件（标记为来自前一个 agent 的输出）
                transfer_event = Event(
                    event_type=EventType.USER_MESSAGE,
                    content=f"[来自 {self.sub_agents[i-1].name} 的输出]\n{last_output}",
                    author="system",
                    timestamp=time.time(),
                    metadata={
                        'sequential_transfer': True,
                        'from_agent': self.sub_agents[i-1].name,
                        'to_agent': sub_agent.name,
                    }
                )
                session.add_event(transfer_event)
                logger.debug(f"[{self.name}] Transferred output from {self.sub_agents[i-1].name} to {sub_agent.name}")
            
            # 执行当前 agent
            agent_output = None
            has_model_response = False
            
            async for event in sub_agent.run_async(session, llm):
                # 标记来源
                event.metadata['sequential_agent'] = self.name
                event.metadata['sequential_index'] = i
                yield event
                
                # 捕获当前 agent 的输出（用于传递给下一个 agent）
                if event.event_type.value == 'model_response':
                    has_model_response = True
                    if not event.metadata.get('partial', False) and event.content:
                        agent_output = str(event.content)
            
            # 更新 last_output：如果有输出则用输出，否则标记为 None（表示无有效输出）
            if agent_output:
                last_output = agent_output
                logger.info(f"[{self.name}] {sub_agent.name} output: {last_output[:100]}...")
            elif has_model_response:
                # 有 model_response 事件但没有 content（可能是错误）
                last_output = f"[错误: {sub_agent.name} 执行失败或返回空结果]"
                logger.warning(f"[{self.name}] {sub_agent.name} returned empty/error response")
            else:
                # 完全没有 model_response 事件（严重错误）
                last_output = None
                logger.error(f"[{self.name}] {sub_agent.name} produced no model_response event")
        
        logger.info(f"[{self.name}] Sequential execution completed")
    
    def _get_last_user_message(self, session: 'Session') -> str:
        """获取 session 中最后一条用户消息"""
        for event in reversed(session.events):
            if event.event_type.value == 'user_message':
                return str(event.content)
        return ""
