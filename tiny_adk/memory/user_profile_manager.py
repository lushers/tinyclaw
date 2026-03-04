"""
用户画像管理器 v2

设计理念：
- 用户画像是 Markdown 自由文本，由 LLM 自主归纳
- 异步后台更新，不阻塞主对话流程
- 分层记忆：
  - 短期：依赖 conversation 记忆（实时）
  - 长期：profile 在后台更新，下一轮对话加载

为什么用 Markdown 而非 JSON：
- 信息天然有交叉和歧义，强行分类反而麻烦
- LLM 更擅长自由文本归纳
- 更灵活，可以包含任意类型的信息
"""

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from ..models import BaseLlm

from .memory_entry import MemoryEntry, MemoryType

logger = logging.getLogger(__name__)


# ============================================================================
# 提示词模板
# ============================================================================

UPDATE_PROFILE_PROMPT = """你是用户画像归纳助手。请将新信息融合到现有画像中。

## 现有画像
{current_profile}

## 新信息
{new_info}

## 要求
1. 保留现有画像中的有效信息
2. 将新信息自然地融入画像
3. 如有冲突，以新信息为准
4. 去除重复信息
5. 保持简洁，每条信息一行
6. 使用 Markdown 格式，可以用标题分类（但不强制）

## 输出
直接输出更新后的画像文本，不要其他解释。
"""

EXTRACT_INFO_PROMPT = """从以下内容中提取关于用户的关键信息。

## 内容
{content}

## 提取要求
只提取**关于用户本人**的信息，例如：
- 基本情况（健康、位置、职业等）
- 偏好和习惯
- 家庭信息
- 重要事实
- 当前需求

不要提取一般性知识或助手说的内容。

## 输出格式
简洁的条目列表，每条一行。如果没有新的用户信息，输出"无新信息"。
"""


# ============================================================================
# 配置
# ============================================================================

@dataclass
class UserProfileConfig:
    """用户画像配置"""
    
    # 是否启用 LLM 更新
    enable_llm_update: bool = True
    
    # 对话归纳周期（每 N 轮用户消息后触发）
    conversation_summary_interval: int = 5
    
    # 画像最大长度（字符）
    max_profile_length: int = 2000
    
    # LLM 调用参数
    temperature: float = 0.3
    max_tokens: int = 2048
    
    # 是否打印调试日志
    debug: bool = False


# ============================================================================
# 用户画像管理器
# ============================================================================

class UserProfileManager:
    """
    用户画像管理器 v2
    
    核心特性：
    - Markdown 自由文本格式（非 JSON）
    - 异步后台更新（不阻塞对话）
    - 分层记忆设计
    
    使用示例:
        manager = UserProfileManager(llm=my_llm)
        
        # 获取画像（用于注入 prompt）
        profile = await manager.get_profile(memory_service, user_id, app_name)
        
        # 后台更新（不阻塞）
        manager.schedule_update_from_note(memory_service, user_id, note, app_name)
    """
    
    # 空画像
    EMPTY_PROFILE = ""
    
    def __init__(
        self,
        llm: Optional['BaseLlm'] = None,
        config: Optional[UserProfileConfig] = None,
    ):
        self.llm = llm
        self.config = config or UserProfileConfig()
        
        # 后台任务追踪
        # {(user_id, app_name): Task}
        self._update_tasks: dict[tuple[str, str], asyncio.Task] = {}
        
        # 对话轮数追踪
        # {(user_id, session_id): turn_count}
        self._conversation_turns: dict[tuple[str, str], int] = {}
    
    def set_llm(self, llm: 'BaseLlm') -> None:
        """设置 LLM 实例"""
        self.llm = llm
    
    # ==================== 获取画像 ====================
    
    async def get_profile(
        self,
        memory_service,
        user_id: str,
        app_name: str = "",
    ) -> str:
        """
        获取用户画像（Markdown 文本）
        
        Args:
            memory_service: 记忆服务
            user_id: 用户 ID
            app_name: 应用名称
            
        Returns:
            画像文本（Markdown 格式）
        """
        try:
            result = await memory_service.search(
                query="user_profile",
                app_name=app_name,
                user_id=user_id,
                limit=100,
                score_threshold=0.0,
            )
            
            # 找到 source=user_profile 的最新记忆
            latest_profile = None
            latest_time = None
            for entry in result.entries:
                if entry.metadata.get('source') == 'user_profile':
                    if latest_time is None or entry.timestamp > latest_time:
                        latest_profile = entry.content
                        latest_time = entry.timestamp
            
            return latest_profile or self.EMPTY_PROFILE
            
        except Exception as e:
            self._debug(f"Failed to get profile: {e}")
            return self.EMPTY_PROFILE
    
    def get_profile_sync(
        self,
        memory_service,
        user_id: str,
        app_name: str = "",
    ) -> str:
        """同步版本的获取画像"""
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                # 在已有事件循环中，直接搜索
                return self._get_profile_sync_impl(memory_service, user_id, app_name)
            return loop.run_until_complete(self.get_profile(memory_service, user_id, app_name))
        except RuntimeError:
            return asyncio.run(self.get_profile(memory_service, user_id, app_name))
    
    def _get_profile_sync_impl(
        self,
        memory_service,
        user_id: str,
        app_name: str = "",
    ) -> str:
        """同步实现"""
        try:
            result = memory_service.search_sync(
                query="user_profile",
                app_name=app_name,
                user_id=user_id,
                limit=100,
                score_threshold=0.0,
            )
            
            latest_profile = None
            latest_time = None
            for entry in result.entries:
                if entry.metadata.get('source') == 'user_profile':
                    if latest_time is None or entry.timestamp > latest_time:
                        latest_profile = entry.content
                        latest_time = entry.timestamp
            
            return latest_profile or self.EMPTY_PROFILE
        except Exception as e:
            self._debug(f"Failed to get profile sync: {e}")
            return self.EMPTY_PROFILE
    
    # ==================== 保存画像 ====================
    
    async def save_profile(
        self,
        memory_service,
        user_id: str,
        profile: str,
        app_name: str = "",
    ) -> None:
        """
        保存用户画像（先删除旧的）
        
        Args:
            memory_service: 记忆服务
            user_id: 用户 ID
            profile: 画像文本
            app_name: 应用名称
        """
        # 删除旧画像
        try:
            result = await memory_service.search(
                query="user_profile",
                app_name=app_name,
                user_id=user_id,
                limit=100,
                score_threshold=0.0,
            )
            
            for entry in result.entries:
                if entry.metadata.get('source') == 'user_profile':
                    try:
                        await memory_service.delete(entry.id)
                        self._debug(f"Deleted old profile: {entry.id[:8]}...")
                    except Exception as e:
                        self._debug(f"Delete failed: {e}")
        except Exception as e:
            self._debug(f"Search for old profiles failed: {e}")
        
        # 保存新画像
        entry = MemoryEntry(
            content=profile,
            memory_type=MemoryType.LONG_TERM,
            author="system",
            app_name=app_name,
            user_id=user_id,
            metadata={
                "source": "user_profile",
                "updated_at": datetime.now().isoformat(),
            },
        )
        await memory_service.add(entry)
        self._debug("New profile saved")
    
    # ==================== 异步后台更新 ====================
    
    def schedule_update_from_note(
        self,
        memory_service,
        user_id: str,
        note_content: str,
        app_name: str = "",
    ) -> None:
        """
        后台异步更新画像（从笔记）
        
        不阻塞调用方，立即返回。更新在后台进行。
        
        Args:
            memory_service: 记忆服务
            user_id: 用户 ID
            note_content: 笔记内容
            app_name: 应用名称
        """
        if not self.llm or not self.config.enable_llm_update:
            return
        
        task_key = (user_id, app_name)
        
        # 取消之前的任务（如果有）
        if task_key in self._update_tasks:
            old_task = self._update_tasks[task_key]
            if not old_task.done():
                old_task.cancel()
        
        # 创建新的后台任务
        task = asyncio.create_task(
            self._update_from_note_async(memory_service, user_id, note_content, app_name)
        )
        self._update_tasks[task_key] = task
        
        # 任务完成后清理
        def cleanup(t):
            if task_key in self._update_tasks and self._update_tasks[task_key] is t:
                del self._update_tasks[task_key]
        
        task.add_done_callback(cleanup)
        self._debug(f"Scheduled profile update from note for user={user_id}")
    
    def schedule_update_from_conversation(
        self,
        memory_service,
        user_id: str,
        messages: list[dict],
        app_name: str = "",
        session_id: str = "",
        force: bool = False,
    ) -> bool:
        """
        后台异步更新画像（从对话）
        
        按周期触发，不阻塞调用方。
        
        Args:
            memory_service: 记忆服务
            user_id: 用户 ID
            messages: 对话消息列表
            app_name: 应用名称
            session_id: 会话 ID
            force: 强制更新（忽略周期检查）
            
        Returns:
            是否触发了更新
        """
        if not self.llm or not self.config.enable_llm_update:
            return False
        
        # 检查是否达到归纳周期
        session_key = (user_id, session_id)
        user_turns = sum(1 for m in messages if m.get('role') == 'user')
        
        # 更新轮数
        self._conversation_turns[session_key] = user_turns
        
        # 检查是否需要归纳
        if not force:
            if user_turns < self.config.conversation_summary_interval:
                return False
            if user_turns % self.config.conversation_summary_interval != 0:
                return False
        
        task_key = (user_id, app_name)
        
        # 取消之前的任务
        if task_key in self._update_tasks:
            old_task = self._update_tasks[task_key]
            if not old_task.done():
                old_task.cancel()
        
        # 创建新的后台任务
        task = asyncio.create_task(
            self._update_from_conversation_async(memory_service, user_id, messages, app_name)
        )
        self._update_tasks[task_key] = task
        
        def cleanup(t):
            if task_key in self._update_tasks and self._update_tasks[task_key] is t:
                del self._update_tasks[task_key]
        
        task.add_done_callback(cleanup)
        self._debug(f"Scheduled profile update from conversation for user={user_id} (turns={user_turns})")
        return True
    
    def is_updating(self, user_id: str, app_name: str = "") -> bool:
        """检查是否有后台更新任务在运行"""
        task_key = (user_id, app_name)
        if task_key in self._update_tasks:
            return not self._update_tasks[task_key].done()
        return False
    
    # ==================== 同步阻塞更新（保留兼容性） ====================
    
    async def update_from_note(
        self,
        memory_service,
        user_id: str,
        note_content: str,
        app_name: str = "",
    ) -> str:
        """
        从笔记更新画像（同步阻塞版本）
        
        注意：推荐使用 schedule_update_from_note 异步版本
        """
        return await self._update_from_note_async(memory_service, user_id, note_content, app_name)
    
    async def update_from_conversation(
        self,
        memory_service,
        user_id: str,
        messages: list[dict],
        app_name: str = "",
        session_id: str = "",
        force: bool = False,
    ) -> Optional[str]:
        """
        从对话更新画像（同步阻塞版本）
        
        注意：推荐使用 schedule_update_from_conversation 异步版本
        """
        # 检查周期
        session_key = (user_id, session_id)
        user_turns = sum(1 for m in messages if m.get('role') == 'user')
        self._conversation_turns[session_key] = user_turns
        
        if not force:
            if user_turns < self.config.conversation_summary_interval:
                return None
            if user_turns % self.config.conversation_summary_interval != 0:
                return None
        
        return await self._update_from_conversation_async(memory_service, user_id, messages, app_name)
    
    # ==================== 格式化 ====================
    
    def format_profile_for_prompt(self, profile: str) -> str:
        """
        格式化画像用于 prompt 注入
        
        Args:
            profile: 画像文本
            
        Returns:
            格式化的文本
        """
        if not profile or not profile.strip():
            return ""
        
        return f"### 用户画像\n{profile.strip()}"
    
    # ==================== 内部方法 ====================
    
    async def _update_from_note_async(
        self,
        memory_service,
        user_id: str,
        note_content: str,
        app_name: str,
    ) -> str:
        """后台更新（从笔记）"""
        try:
            # 获取当前画像
            current_profile = await self.get_profile(memory_service, user_id, app_name)
            self._debug(f"Current profile: {current_profile[:200] if current_profile else 'empty'}...")
            
            # 提取笔记中的用户信息
            extracted_info = await self._extract_info(note_content)
            self._debug(f"Extracted: {extracted_info[:200] if extracted_info else 'none'}...")
            
            if not extracted_info or extracted_info == "无新信息":
                return current_profile
            
            # 融合更新
            updated_profile = await self._merge_profile(current_profile, extracted_info)
            self._debug(f"Updated profile: {updated_profile[:200] if updated_profile else 'empty'}...")
            
            # 保存
            await self.save_profile(memory_service, user_id, updated_profile, app_name)
            
            print(f"  📝 User profile updated")
            return updated_profile
            
        except asyncio.CancelledError:
            self._debug("Profile update cancelled")
            raise
        except Exception as e:
            self._debug(f"Profile update failed: {e}")
            import traceback
            traceback.print_exc()
            return await self.get_profile(memory_service, user_id, app_name)
    
    async def _update_from_conversation_async(
        self,
        memory_service,
        user_id: str,
        messages: list[dict],
        app_name: str,
    ) -> str:
        """后台更新（从对话）"""
        try:
            # 格式化对话
            conv_text = "\n".join([
                f"{'用户' if m['role'] == 'user' else '助手'}: {m['content']}"
                for m in messages[-20:]  # 最近 20 条
            ])
            
            # 获取当前画像
            current_profile = await self.get_profile(memory_service, user_id, app_name)
            
            # 提取对话中的用户信息
            extracted_info = await self._extract_info(conv_text)
            
            if not extracted_info or extracted_info == "无新信息":
                return current_profile
            
            # 融合更新
            updated_profile = await self._merge_profile(current_profile, extracted_info)
            
            # 保存
            await self.save_profile(memory_service, user_id, updated_profile, app_name)
            
            logger.info(f"Updated user profile from conversation")
            print(f"  📝 User profile updated from conversation")
            return updated_profile
            
        except asyncio.CancelledError:
            self._debug("Profile update cancelled")
            raise
        except Exception as e:
            self._debug(f"Profile update from conversation failed: {e}")
            return await self.get_profile(memory_service, user_id, app_name)
    
    async def _extract_info(self, content: str) -> str:
        """提取用户信息"""
        prompt = EXTRACT_INFO_PROMPT.format(content=content)
        result = await self._call_llm(prompt)
        return self._clean_llm_output(result)
    
    async def _merge_profile(self, current_profile: str, new_info: str) -> str:
        """融合画像"""
        if not current_profile or not current_profile.strip():
            current_profile = "（空）"
        
        prompt = UPDATE_PROFILE_PROMPT.format(
            current_profile=current_profile,
            new_info=new_info,
        )
        
        result = await self._call_llm(prompt)
        merged = self._clean_llm_output(result)
        
        # 限制长度
        if len(merged) > self.config.max_profile_length:
            merged = merged[:self.config.max_profile_length] + "\n..."
        
        return merged
    
    def _clean_llm_output(self, text: str) -> str:
        """清理 LLM 输出"""
        # 过滤 <think>...</think> 标签
        text = re.sub(r'<think>[\s\S]*?</think>', '', text)
        text = re.sub(r'<think>[\s\S]*$', '', text)
        return text.strip()
    
    async def _call_llm(self, prompt: str) -> str:
        """调用 LLM"""
        if not self.llm:
            return ""
        
        try:
            from ..models import LlmRequest
            
            request = LlmRequest(
                temperature=self.config.temperature,
                max_tokens=self.config.max_tokens,
            )
            request.add_message("user", prompt)
            
            response_text = ""
            async for response in self.llm.generate_async(request, stream=False):
                if not response.partial:
                    response_text = response.content or ""
            
            return response_text.strip()
            
        except Exception as e:
            self._debug(f"LLM call failed: {e}")
            return ""
    
    def _debug(self, msg: str) -> None:
        """打印调试日志"""
        if self.config.debug:
            print(f"[Profile] {msg}")


# ============================================================================
# 便捷导出
# ============================================================================

# 默认管理器实例
user_profile_manager = UserProfileManager()
