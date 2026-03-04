"""
LLM 驱动的记忆提取与归纳系统

设计理念：
- 用 LLM 理解多轮对话，提取关键信息
- 分层存储：短期对话 → 长期事实 → 用户画像
- 定期归纳：压缩历史记忆，生成摘要

工作流程：
1. 对话后提取：每次对话后，用 LLM 提取用户偏好、重要事实
2. 定期归纳：周期性归纳和压缩记忆
3. 检索时增强：生成结构化的用户上下文

使用方式：
    from tiny_adk.memory import LLMMemoryExtractor
    
    extractor = LLMMemoryExtractor(llm=my_llm)
    
    # 从对话中提取记忆
    memories = await extractor.extract_from_conversation(messages)
    
    # 归纳用户画像
    profile = await extractor.generate_user_profile(all_memories)
"""

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from ..models import BaseLlm

from .memory_entry import MemoryEntry, MemoryType

logger = logging.getLogger(__name__)


# ============================================================================
# 提示词模板
# ============================================================================

EXTRACT_MEMORY_PROMPT = """你是一个记忆提取助手。请分析以下对话，提取关于用户的关键信息。

## 对话内容
{conversation}

## 提取要求
请从对话中提取以下类型的信息（如果存在）：

1. **用户偏好** (preferences)：喜好、习惯、品味等
   - 例如：喜欢的食物、音乐、颜色、活动等
   
2. **个人信息** (personal_info)：基本信息、家庭成员等
   - 例如：有宝宝、住在北京、在科技公司工作等
   
3. **重要事实** (facts)：用户明确提到的事实
   - 例如：看过某部电影、去过某个地方等

4. **待办/需求** (needs)：用户的需求、计划等
   - 例如：想找餐厅、计划旅行等

## 输出格式
请以 JSON 格式输出，只输出 JSON，不要有其他内容：
```json
{
  "preferences": ["偏好1", "偏好2"],
  "personal_info": ["信息1", "信息2"],
  "facts": ["事实1", "事实2"],
  "needs": ["需求1"]
}
```

如果某个类别没有相关信息，返回空数组。
注意：只提取明确的信息，不要推测或臆造。
"""

SUMMARIZE_MEMORIES_PROMPT = """你是一个记忆归纳助手。请将以下记忆条目归纳成简洁的用户画像。

## 记忆条目
{memories}

## 归纳要求
请将这些记忆归纳成结构化的用户画像，包括：

1. **基本信息**：年龄、职业、家庭等
2. **偏好特征**：喜好、习惯、品味
3. **历史互动**：重要的过往对话要点

## 输出格式
请以 JSON 格式输出：
```json
{
  "basic_info": "简短的基本信息描述",
  "preferences": ["偏好1", "偏好2", "偏好3"],
  "interaction_summary": "与用户的互动摘要"
}
```

要求：
- 简洁明了，每项不超过50字
- 偏好列表最多5项
- 去除重复和冗余信息
"""

GENERATE_CONTEXT_PROMPT = """基于以下用户记忆，生成一个简洁的用户上下文描述。

## 用户记忆
{memories}

## 当前查询
{query}

## 要求
生成一个简短的用户上下文（不超过200字），帮助 AI 助手更好地回应用户。
包括：
1. 与当前查询相关的用户偏好
2. 重要的背景信息

直接输出文本，不需要 JSON 格式。
"""


# ============================================================================
# 配置
# ============================================================================

@dataclass
class LLMMemoryConfig:
    """LLM 记忆系统配置"""
    
    # 是否启用 LLM 提取
    enable_extraction: bool = True
    
    # 提取的最小对话轮数（少于这个数不提取）
    min_turns_for_extraction: int = 2
    
    # 归纳的触发阈值（记忆条数超过这个数触发归纳）
    summarize_threshold: int = 20
    
    # 用户画像最大长度
    max_profile_length: int = 500
    
    # 提取超时（秒）
    extraction_timeout: float = 30.0


# ============================================================================
# LLM 记忆提取器
# ============================================================================

class LLMMemoryExtractor:
    """
    LLM 驱动的记忆提取器
    
    功能：
    - 从多轮对话中提取关键信息
    - 归纳生成用户画像
    - 生成检索增强的上下文
    """
    
    def __init__(
        self,
        llm: Optional['BaseLlm'] = None,
        config: Optional[LLMMemoryConfig] = None,
    ):
        self.llm = llm
        self.config = config or LLMMemoryConfig()
    
    def set_llm(self, llm: 'BaseLlm') -> None:
        """设置 LLM 实例"""
        self.llm = llm
    
    async def extract_from_conversation(
        self,
        messages: list[dict],
        app_name: str = "",
        user_id: str = "",
        session_id: str = "",
    ) -> list[MemoryEntry]:
        """
        从对话中提取记忆
        
        Args:
            messages: 对话消息列表 [{"role": "user/assistant", "content": "..."}]
            app_name: 应用名称
            user_id: 用户 ID
            session_id: 会话 ID
            
        Returns:
            提取的记忆条目列表
        """
        if not self.llm:
            logger.warning("LLM not configured, skipping extraction")
            return []
        
        if not self.config.enable_extraction:
            return []
        
        # 检查对话轮数
        user_turns = sum(1 for m in messages if m.get('role') == 'user')
        if user_turns < self.config.min_turns_for_extraction:
            return []
        
        # 格式化对话
        conversation_text = self._format_conversation(messages)
        
        # 调用 LLM 提取
        prompt = EXTRACT_MEMORY_PROMPT.format(conversation=conversation_text)
        
        try:
            from ..models import LlmRequest
            
            request = LlmRequest(temperature=1.0, max_tokens=1000)
            request.add_message("user", prompt)
            
            response_text = ""
            async for response in self.llm.generate_async(request, stream=False):
                if not response.partial:
                    response_text = response.content or ""
            
            # 解析结果
            extracted = self._parse_extraction_result(response_text)
            
            # 转换为 MemoryEntry
            entries = []
            timestamp = datetime.now()
            
            for category, items in extracted.items():
                for item in items:
                    if not item or len(item) < 3:
                        continue
                    
                    entry = MemoryEntry(
                        content=item,
                        memory_type=MemoryType.LONG_TERM,
                        author="system",  # LLM 提取的
                        app_name=app_name,
                        user_id=user_id,
                        session_id=session_id,
                        timestamp=timestamp,
                        metadata={
                            "source": "llm_extraction",
                            "category": category,
                        },
                    )
                    entries.append(entry)
            
            logger.info(f"Extracted {len(entries)} memories from conversation")
            return entries
            
        except Exception as e:
            logger.error(f"Failed to extract memories: {e}")
            return []
    
    def extract_from_conversation_sync(
        self,
        messages: list[dict],
        app_name: str = "",
        user_id: str = "",
        session_id: str = "",
    ) -> list[MemoryEntry]:
        """同步版本"""
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                # 在已有事件循环中，返回空列表（避免死锁）
                logger.warning("Cannot run sync extraction in running event loop")
                return []
            return loop.run_until_complete(
                self.extract_from_conversation(messages, app_name, user_id, session_id)
            )
        except RuntimeError:
            return asyncio.run(
                self.extract_from_conversation(messages, app_name, user_id, session_id)
            )
    
    async def generate_user_profile(
        self,
        memories: list[MemoryEntry],
    ) -> dict[str, Any]:
        """
        归纳生成用户画像
        
        Args:
            memories: 记忆条目列表
            
        Returns:
            用户画像字典
        """
        if not self.llm or not memories:
            return {}
        
        # 格式化记忆
        memories_text = self._format_memories(memories)
        
        prompt = SUMMARIZE_MEMORIES_PROMPT.format(memories=memories_text)
        
        try:
            from ..models import LlmRequest
            
            request = LlmRequest(temperature=1.0, max_tokens=500)
            request.add_message("user", prompt)
            
            response_text = ""
            async for response in self.llm.generate_async(request, stream=False):
                if not response.partial:
                    response_text = response.content or ""
            
            return self._parse_json_response(response_text)
            
        except Exception as e:
            logger.error(f"Failed to generate user profile: {e}")
            return {}
    
    async def generate_context(
        self,
        memories: list[MemoryEntry],
        query: str,
    ) -> str:
        """
        生成检索增强的用户上下文
        
        Args:
            memories: 相关记忆
            query: 当前用户查询
            
        Returns:
            上下文文本
        """
        if not self.llm or not memories:
            return ""
        
        memories_text = self._format_memories(memories)
        prompt = GENERATE_CONTEXT_PROMPT.format(memories=memories_text, query=query)
        
        try:
            from ..models import LlmRequest
            
            request = LlmRequest(temperature=1.0, max_tokens=300)
            request.add_message("user", prompt)
            
            response_text = ""
            async for response in self.llm.generate_async(request, stream=False):
                if not response.partial:
                    response_text = response.content or ""
            
            return response_text.strip()
            
        except Exception as e:
            logger.error(f"Failed to generate context: {e}")
            return ""
    
    # ==================== 辅助方法 ====================
    
    def _format_conversation(self, messages: list[dict]) -> str:
        """格式化对话为文本"""
        lines = []
        for msg in messages:
            role = msg.get('role', 'unknown')
            content = msg.get('content', '')
            if role == 'user':
                lines.append(f"用户: {content}")
            elif role == 'assistant':
                lines.append(f"助手: {content}")
        return "\n".join(lines)
    
    def _format_memories(self, memories: list[MemoryEntry]) -> str:
        """格式化记忆为文本"""
        lines = []
        for m in memories[:20]:  # 最多20条
            category = m.metadata.get('category', 'general')
            time_str = m.timestamp.strftime("%Y-%m-%d")
            lines.append(f"[{time_str}] [{category}] {m.content}")
        return "\n".join(lines)
    
    def _parse_extraction_result(self, text: str) -> dict[str, list[str]]:
        """解析 LLM 提取结果"""
        result = {
            "preferences": [],
            "personal_info": [],
            "facts": [],
            "needs": [],
        }
        
        parsed = self._parse_json_response(text)
        if parsed:
            for key in result.keys():
                if key in parsed and isinstance(parsed[key], list):
                    result[key] = [str(item) for item in parsed[key] if item]
        
        return result
    
    def _parse_json_response(self, text: str) -> dict:
        """解析 JSON 响应"""
        try:
            # 尝试直接解析
            return json.loads(text)
        except json.JSONDecodeError:
            pass
        
        # 尝试提取 JSON 块
        import re
        json_match = re.search(r'```json\s*([\s\S]*?)\s*```', text)
        if json_match:
            try:
                return json.loads(json_match.group(1))
            except json.JSONDecodeError:
                pass
        
        # 尝试提取 { } 块
        json_match = re.search(r'\{[\s\S]*\}', text)
        if json_match:
            try:
                return json.loads(json_match.group(0))
            except json.JSONDecodeError:
                pass
        
        return {}


# ============================================================================
# 便捷导出
# ============================================================================

# 默认配置的提取器
llm_memory_extractor = LLMMemoryExtractor()

