"""
智能记忆系统 - 分层记忆融合

设计理念：
- 短期记忆：当前会话的最近对话（由 Session 自动管理）
- 长期记忆：跨会话的重要信息，需要摘要压缩
- 实体记忆：关于特定实体的结构化知识（人、地点、偏好）

记忆融合策略：
1. 根据用户查询的相关性动态检索
2. 长期记忆自动摘要，避免 prompt 过长
3. 实体信息结构化呈现
4. 按重要性排序，限制总 token 数

使用方式：
    from tiny_adk.memory import SmartPreloadMemoryTool
    
    agent = LlmAgent(
        tools=[SmartPreloadMemoryTool()],
        ...
    )
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Optional

from ..tools import BaseTool
from .memory_entry import MemoryEntry

logger = logging.getLogger(__name__)


# ============================================================================
# 配置
# ============================================================================

@dataclass
class SmartMemoryConfig:
    """智能记忆系统配置"""
    
    # 各类型记忆的最大条数
    max_short_term: int = 5      # 短期记忆（最近对话）
    max_long_term: int = 10      # 长期记忆（重要信息）
    max_entity: int = 10         # 实体记忆
    
    # 各类型记忆的最大字符数
    max_chars_short_term: int = 500
    max_chars_long_term: int = 800
    max_chars_entity: int = 400
    
    # 总最大字符数
    max_total_chars: int = 2000
    
    # 短期记忆的时间范围（多久以内算短期）
    short_term_hours: int = 24
    
    # 是否启用记忆摘要（需要 LLM 支持）
    enable_summarization: bool = False


# ============================================================================
# 实体提取器
# ============================================================================

class EntityExtractor:
    """
    实体信息提取器
    
    从对话中提取结构化的实体信息，如：
    - 人物：用户、家人、朋友
    - 偏好：喜欢的食物、颜色、活动
    - 地点：家、公司、常去的地方
    """
    
    # 预定义的实体类型和关键词
    ENTITY_PATTERNS = {
        'food_preference': {
            'keywords': ['喜欢吃', '爱吃', '最喜欢', '偏好', '口味', '不吃', '讨厌吃', 
                        'favorite food', 'like to eat', 'prefer', 'vegetarian', 'vegan'],
            'label': '食物偏好',
            'label_en': 'Food Preference',
        },
        'family': {
            'keywords': ['宝宝', '孩子', '老婆', '老公', '爸', '妈', '儿子', '女儿', '家人',
                        'baby', 'child', 'wife', 'husband', 'father', 'mother', 'son', 'daughter', 'family'],
            'label': '家庭成员',
            'label_en': 'Family',
        },
        'location': {
            'keywords': ['住在', '在哪', '公司', '家在', '常去', '地址',
                        'live in', 'located', 'office', 'home', 'address', 'usually go'],
            'label': '常用地点',
            'label_en': 'Location',
        },
        'work': {
            'keywords': ['工作', '职业', '公司', '上班', '同事', '老板',
                        'work', 'job', 'company', 'office', 'colleague', 'boss', 'career'],
            'label': '工作信息',
            'label_en': 'Work',
        },
        'hobby': {
            'keywords': ['爱好', '喜欢', '平时', '周末', '休息时',
                        'hobby', 'like', 'enjoy', 'weekend', 'free time', 'leisure'],
            'label': '兴趣爱好',
            'label_en': 'Hobby',
        },
    }
    
    @classmethod
    def extract_entities(cls, memories: list[MemoryEntry]) -> dict[str, list[str]]:
        """
        从记忆中提取实体信息
        
        只从用户消息中提取，忽略 agent 的回复
        
        Returns:
            {entity_type: [相关内容列表]}
        """
        entities = {k: [] for k in cls.ENTITY_PATTERNS.keys()}
        
        for memory in memories:
            # 只从用户消息中提取实体，忽略 agent 回复
            if memory.author and memory.author != 'user':
                continue
            
            content = memory.content.lower() if memory.content else ""
            
            # 跳过太短或太长的内容
            if len(content) < 5 or len(content) > 500:
                continue
            
            for entity_type, pattern in cls.ENTITY_PATTERNS.items():
                for keyword in pattern['keywords']:
                    if keyword.lower() in content:
                        # 提取包含关键词的句子
                        sentences = []
                        for sep in ['。', '.', '!', '！', '?', '？', '\n', '，', ',']:
                            if sep in memory.content:
                                sentences.extend(memory.content.split(sep))
                                break
                        if not sentences:
                            sentences = [memory.content]
                        
                        for sentence in sentences:
                            sentence = sentence.strip()
                            # 跳过太短或太长的句子
                            if len(sentence) < 3 or len(sentence) > 100:
                                continue
                            if keyword.lower() in sentence.lower():
                                # 避免重复
                                if sentence not in entities[entity_type]:
                                    entities[entity_type].append(sentence)
                        break
        
        # 过滤空的实体类型
        return {k: v for k, v in entities.items() if v}
    
    @classmethod
    def format_entities(cls, entities: dict[str, list[str]], max_chars: int = 400, lang: str = "auto") -> str:
        """格式化实体信息"""
        if not entities:
            return ""
        
        lines = ["### User Profile" if lang == "en" else "### 用户画像"]
        total_chars = 0
        
        for entity_type, items in entities.items():
            if not items:
                continue
            
            pattern = cls.ENTITY_PATTERNS[entity_type]
            label = pattern.get('label_en' if lang == "en" else 'label', entity_type)
            content = "、".join(items[:3]) if lang != "en" else ", ".join(items[:3])
            
            line = f"- **{label}**: {content}"
            if total_chars + len(line) > max_chars:
                break
            
            lines.append(line)
            total_chars += len(line)
        
        return "\n".join(lines) if len(lines) > 1 else ""


# ============================================================================
# 记忆摘要器
# ============================================================================

class MemorySummarizer:
    """
    记忆摘要器
    
    将多条记忆压缩成简洁的摘要
    """
    
    @staticmethod
    def summarize_conversations(
        memories: list[MemoryEntry], 
        max_chars: int = 500,
        user_only: bool = True,
    ) -> str:
        """
        摘要对话记忆
        
        Args:
            memories: 记忆列表
            max_chars: 最大字符数
            user_only: 是否只显示用户消息（默认 True）
        
        策略：
        1. 只保留用户消息（可选）
        2. 按时间排序
        3. 去重
        """
        if not memories:
            return ""
        
        # 过滤：只保留用户消息
        if user_only:
            memories = [m for m in memories if not m.author or m.author == 'user']
        
        if not memories:
            return ""
        
        # 按时间逆序排列
        sorted_memories = sorted(memories, key=lambda m: m.timestamp, reverse=True)
        
        # 去重：相同内容只保留最新的
        seen_contents = set()
        unique_memories = []
        for m in sorted_memories:
            content_key = m.content[:50].lower()  # 用前50字符作为去重键
            if content_key not in seen_contents:
                seen_contents.add(content_key)
                unique_memories.append(m)
        
        # 格式化
        lines = []
        total_chars = 0
        
        for m in unique_memories:
            # 截断过长的内容
            content = m.content[:80] + "..." if len(m.content) > 80 else m.content
            # 清理换行符
            content = content.replace('\n', ' ').strip()
            time_str = m.timestamp.strftime("%m-%d %H:%M")
            
            line = f"[{time_str}] {content}"
            
            if total_chars + len(line) > max_chars:
                break
            
            lines.append(line)
            total_chars += len(line)
        
        return "\n".join(lines)
    
    @staticmethod
    def summarize_notes(memories: list[MemoryEntry], max_chars: int = 300) -> str:
        """摘要用户笔记/保存的信息"""
        if not memories:
            return ""
        
        # 去重
        seen_contents = set()
        unique_notes = []
        for m in memories:
            content_key = m.content[:50].lower()
            if content_key not in seen_contents:
                seen_contents.add(content_key)
                unique_notes.append(m)
        
        lines = []
        total_chars = 0
        
        for m in unique_notes:
            tags = m.metadata.get('tags', [])
            tag_str = f" [{', '.join(tags[:3])}]" if tags else ""  # 最多3个标签
            # 截断并清理内容
            content = m.content[:60] + "..." if len(m.content) > 60 else m.content
            content = content.replace('\n', ' ').strip()
            
            line = f"• {content}{tag_str}"
            
            if total_chars + len(line) > max_chars:
                break
            
            lines.append(line)
            total_chars += len(line)
        
        return "\n".join(lines)


# ============================================================================
# 智能预加载工具
# ============================================================================

class SmartPreloadMemoryTool(BaseTool):
    """
    智能记忆预加载工具
    
    特点：
    - 分层处理：短期/长期/实体记忆
    - 自动摘要：避免 prompt 过长
    - 智能融合：根据查询相关性排序
    - 用户画像：提取结构化实体信息
    
    使用方式：
        from tiny_adk.memory import SmartPreloadMemoryTool
        
        agent = LlmAgent(
            tools=[SmartPreloadMemoryTool()],
            ...
        )
    """
    
    name: str = "smart_preload_memory"
    description: str = "Intelligently preload and fuse memories (internal use only)"
    
    # 标记：这是一个预处理工具，不暴露给模型
    is_preprocessing: bool = True
    
    # 配置（声明为 Pydantic 字段，使用 default_factory）
    config: SmartMemoryConfig = None  # type: ignore
    
    # 用户画像管理器（可选）
    profile_manager: Any = None  # type: ignore
    
    def __init__(
        self, 
        config: Optional[SmartMemoryConfig] = None, 
        profile_manager: Any = None,
        **data
    ):
        super().__init__(**data)
        # 使用 object.__setattr__ 绕过 Pydantic 的验证
        object.__setattr__(self, 'config', config or SmartMemoryConfig())
        object.__setattr__(self, 'profile_manager', profile_manager)
    
    def _classify_memories(self, entries: list[MemoryEntry]) -> tuple[list, list, list, list]:
        """
        按类型和时间分类记忆
        
        Returns:
            (short_term, long_term, user_notes, llm_extracted)
        """
        now = datetime.now()
        short_term_cutoff = now - timedelta(hours=self.config.short_term_hours)
        
        short_term = []      # 最近对话
        long_term = []       # 长期重要信息
        user_notes = []      # 用户保存的笔记
        llm_extracted = []   # LLM 提取的关键信息
        
        for entry in entries:
            source = entry.metadata.get('source', '')
            
            # LLM 提取的关键信息（最高优先级）
            if source == 'llm_extraction':
                llm_extracted.append(entry)
            # 用户主动保存的笔记
            elif source == 'user_note':
                user_notes.append(entry)
            # 短期记忆（最近24小时内的对话）
            elif entry.timestamp > short_term_cutoff:
                short_term.append(entry)
            # 长期记忆
            else:
                long_term.append(entry)
        
        return short_term, long_term, user_notes, llm_extracted
    
    def _build_context_text(
        self,
        short_term: list[MemoryEntry],
        long_term: list[MemoryEntry],
        user_notes: list[MemoryEntry],
        llm_extracted: Optional[list[MemoryEntry]] = None,
    ) -> Optional[str]:
        """构建上下文文本"""
        llm_extracted = llm_extracted or []
        
        # 生成各部分内容
        sections = []
        total_chars = 0
        
        # 1. 用户画像
        # 优先使用 LLM 提取的信息，如果没有则使用关键词提取
        if llm_extracted:
            profile_text = self._build_llm_profile(llm_extracted)
            if profile_text:
                sections.append(profile_text)
                total_chars += len(profile_text)
        else:
            # 回退到关键词提取
            all_memories = short_term + long_term + user_notes
            entities = EntityExtractor.extract_entities(all_memories)
            entity_text = EntityExtractor.format_entities(
                entities, 
                max_chars=self.config.max_chars_entity
            )
            if entity_text:
                sections.append(entity_text)
                total_chars += len(entity_text)
        
        # 2. 用户保存的重要信息
        if user_notes and total_chars < self.config.max_total_chars:
            remaining_chars = min(
                self.config.max_chars_long_term,
                self.config.max_total_chars - total_chars
            )
            notes_text = MemorySummarizer.summarize_notes(
                user_notes[:self.config.max_long_term],
                max_chars=remaining_chars
            )
            if notes_text:
                sections.append(f"### Saved Notes\n{notes_text}")
                total_chars += len(notes_text)
        
        # 3. 相关历史对话
        relevant_conversations = short_term + long_term
        if relevant_conversations and total_chars < self.config.max_total_chars:
            remaining_chars = min(
                self.config.max_chars_short_term + self.config.max_chars_long_term,
                self.config.max_total_chars - total_chars
            )
            conv_text = MemorySummarizer.summarize_conversations(
                relevant_conversations[:self.config.max_short_term + self.config.max_long_term],
                max_chars=remaining_chars
            )
            if conv_text:
                sections.append(f"### Past Conversations\n{conv_text}")
        
        if not sections:
            return None
        
        return "\n\n".join(sections)
    
    def _build_llm_profile(self, llm_extracted: list[MemoryEntry]) -> str:
        """
        基于 LLM 提取的信息构建用户画像
        
        LLM 提取的记忆会带有 category 字段：
        - preferences: 用户偏好
        - personal_info: 个人信息
        - facts: 事实
        - needs: 需求
        """
        if not llm_extracted:
            return ""
        
        # 按类别分组
        categories: dict[str, list[str]] = {}
        seen = set()
        
        for entry in llm_extracted:
            category = entry.metadata.get('category', 'other')
            content = entry.content.strip()
            
            # 去重
            if content in seen or len(content) < 3:
                continue
            seen.add(content)
            
            if category not in categories:
                categories[category] = []
            categories[category].append(content)
        
        # 格式化输出
        lines = ["### 用户画像"]
        
        # 定义类别显示名称和顺序
        category_names = {
            'preferences': '偏好',
            'personal_info': '个人信息',
            'facts': '已知事实',
            'needs': '需求',
        }
        
        total_chars = 0
        max_chars = self.config.max_chars_entity
        
        for cat_key, cat_name in category_names.items():
            if cat_key in categories and categories[cat_key]:
                items = categories[cat_key][:5]  # 每个类别最多5项
                for item in items:
                    if total_chars + len(item) > max_chars:
                        break
                    lines.append(f"- **{cat_name}**: {item}")
                    total_chars += len(item)
        
        if len(lines) <= 1:
            return ""
        
        return "\n".join(lines)
    
    async def process_llm_request(
        self,
        context: Any,  # MemoryToolContext
    ) -> Optional[str]:
        """
        智能预加载记忆
        
        处理流程：
        1. 优先获取 LLM 维护的用户画像（如果有 profile_manager）
        2. 检索相关记忆
        3. 构建上下文
        """
        user_query = context.user_query
        if not user_query:
            return None
        
        sections = []
        
        # 1. 优先使用 UserProfileManager 获取用户画像
        if self.profile_manager and hasattr(context, 'memory_service'):
            try:
                user_id = getattr(context, 'user_id', 'user')
                app_name = getattr(context, 'app_name', '')
                profile = await self.profile_manager.get_profile(
                    memory_service=context.memory_service,
                    user_id=user_id,
                    app_name=app_name,
                )
                profile_text = self.profile_manager.format_profile_for_prompt(profile)
                if profile_text:
                    sections.append(profile_text)
            except Exception as e:
                logger.warning(f"Failed to get user profile: {e}")
        
        # 2. 检索相关记忆
        try:
            result = await context.search_memory(user_query)
        except Exception as e:
            logger.warning(f"Smart memory preload failed: {e}")
            result = None
        
        # 3. 如果没有用户画像，使用传统方式构建
        if result and result.entries:
            short_term, long_term, user_notes, llm_extracted = self._classify_memories(result.entries)
            
            # 如果没有从 profile_manager 获取到画像，使用 LLM 提取的信息
            if not sections and llm_extracted:
                profile_text = self._build_llm_profile(llm_extracted)
                if profile_text:
                    sections.append(profile_text)
            
            # 添加相关对话历史（简洁版）
            if short_term:
                conv_text = MemorySummarizer.summarize_conversations(
                    short_term[:self.config.max_short_term],
                    max_chars=self.config.max_chars_short_term,
                    user_only=True,
                )
                if conv_text:
                    sections.append(f"### 最近对话\n{conv_text}")
        
        if not sections:
            return None
        
        memory_content = "\n\n".join(sections)
        
        # 输出格式
        return f"""The following is contextual information about this user from your memory.
Use this information naturally - personalize your response based on their preferences and history.

<<USER_CONTEXT>>
{memory_content}
<</USER_CONTEXT>>
"""
    
    def process_llm_request_sync(
        self,
        context: Any,
    ) -> Optional[str]:
        """同步版本"""
        user_query = context.user_query
        if not user_query:
            return None
        
        try:
            result = context.search_memory_sync(user_query)
        except Exception as e:
            logger.warning(f"Smart memory preload failed: {e}")
            return None
        
        if not result.entries:
            return None
        
        # 分类（包括 LLM 提取的记忆）
        short_term, long_term, user_notes, llm_extracted = self._classify_memories(result.entries)
        
        # 构建上下文（优先使用 LLM 提取的信息）
        memory_content = self._build_context_text(short_term, long_term, user_notes, llm_extracted)
        
        if not memory_content:
            return None
        
        return f"""The following is contextual information about this user from your memory.
Use this information naturally - personalize your response based on their preferences and history.

<<USER_CONTEXT>>
{memory_content}
<</USER_CONTEXT>>
"""
    
    async def run_async(self, args: dict, context: Any = None) -> Any:
        """SmartPreloadMemoryTool 不应该被模型调用"""
        return {"error": "This tool is for internal use only"}
    
    def to_function_declaration(self) -> dict[str, Any]:
        """不生成函数声明（不暴露给模型）"""
        return {}


# ============================================================================
# 预配置的工具实例
# ============================================================================

# 默认配置
smart_preload_memory_tool = SmartPreloadMemoryTool()

# 紧凑配置（用于 token 受限的模型）
compact_smart_memory_tool = SmartPreloadMemoryTool(
    config=SmartMemoryConfig(
        max_short_term=3,
        max_long_term=5,
        max_entity=5,
        max_chars_short_term=300,
        max_chars_long_term=400,
        max_chars_entity=200,
        max_total_chars=1000,
    )
)

# 详细配置（用于 context window 大的模型）
detailed_smart_memory_tool = SmartPreloadMemoryTool(
    config=SmartMemoryConfig(
        max_short_term=10,
        max_long_term=20,
        max_entity=15,
        max_chars_short_term=800,
        max_chars_long_term=1200,
        max_chars_entity=600,
        max_total_chars=3000,
    )
)

