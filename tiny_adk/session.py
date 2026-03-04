"""会话管理 - 维护对话历史和状态（参考 ADK 设计）"""

from __future__ import annotations

import json
import sqlite3
import time
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional
from uuid import uuid4

from .events import Event

if TYPE_CHECKING:
    from .agents import Agent


@dataclass
class Session:
    """
    会话 - 维护一次完整对话的所有事件和状态
    
    核心设计理念:
    - Session 属于特定的 app（通过 app_name 标识）
    - Session 是有状态的，存储所有历史事件
    - Runner 是无状态的，每次执行从 Session 加载历史
    - 这种分离使得会话可以持久化、恢复、跨进程共享
    
    Session 的唯一标识: (app_name, user_id, session_id)
    """
    app_name: str = ""  # 应用名称
    user_id: str = ""   # 用户 ID
    session_id: str = field(default_factory=lambda: str(uuid4()))
    events: list[Event] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    state: dict[str, Any] = field(default_factory=dict)  # 会话状态
    
    @property
    def id(self) -> str:
        """Session ID 的别名（兼容 ADK）"""
        return self.session_id
    
    def add_event(self, event: Event) -> None:
        """添加事件到会话"""
        self.events.append(event)
    
    def get_events(self) -> list[Event]:
        """获取所有事件"""
        return self.events
    
    def get_conversation_history(self) -> list[dict[str, Any]]:
        """
        获取对话历史（用于传给 LLM 的格式）
        
        将事件转换为 LLM 可理解的消息格式
        符合 OpenAI Chat Completion API 规范
        Kimi 等模型要求 assistant+tool_calls 必须包含 reasoning_content
        """
        history = []
        pending_tool_calls = []
        pending_thinking = ""
        
        for event in self.events:
            if event.event_type.value == 'user_message':
                history.append({
                    'role': 'user',
                    'content': event.content,
                })
            
            elif event.event_type.value == 'model_response':
                pending_thinking = event.metadata.get('thinking') or ""
                if event.content:
                    history.append({
                        'role': 'assistant',
                        'content': event.content,
                    })
            
            elif event.event_type.value == 'tool_call':
                # 收集工具调用
                tool_call = event.content
                # 转换为 OpenAI 格式
                pending_tool_calls.append({
                    'id': tool_call.get('id', 'call_unknown'),
                    'type': 'function',
                    'function': {
                        'name': tool_call.get('name', ''),
                        'arguments': self._dict_to_json(tool_call.get('arguments', {})),
                    }
                })
            
            elif event.event_type.value == 'tool_response':
                if pending_tool_calls:
                    history.append({
                        'role': 'assistant',
                        'content': None,
                        'tool_calls': pending_tool_calls,
                        'reasoning_content': pending_thinking or " ",
                    })
                    pending_tool_calls = []
                    pending_thinking = ""
                
                # 添加工具响应
                history.append({
                    'role': 'tool',
                    'content': event.content.get('result', ''),
                    'tool_call_id': event.content.get('call_id', 'call_unknown'),
                })
        
        if pending_tool_calls:
            history.append({
                'role': 'assistant',
                'content': None,
                'tool_calls': pending_tool_calls,
                'reasoning_content': pending_thinking or " ",
            })
        
        return history
    
    def _dict_to_json(self, obj: Any) -> str:
        """将字典转为 JSON 字符串"""
        import json
        if isinstance(obj, str):
            return obj
        return json.dumps(obj, ensure_ascii=False)
    
    def clear(self) -> None:
        """清空会话"""
        self.events.clear()
    
    def to_dict(self) -> dict[str, Any]:
        """序列化为字典"""
        return {
            'app_name': self.app_name,
            'user_id': self.user_id,
            'session_id': self.session_id,
            'events': [e.to_dict() for e in self.events],
            'metadata': self.metadata,
            'state': self.state,
        }
    
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Session:
        """从字典反序列化"""
        return cls(
            app_name=data.get('app_name', ''),
            user_id=data.get('user_id', ''),
            session_id=data['session_id'],
            events=[Event.from_dict(e) for e in data['events']],
            metadata=data.get('metadata', {}),
            state=data.get('state', {}),
        )


# ==================== SessionService ====================

class SessionService:
    """
    Session 持久化服务（参考 ADK 设计）
    
    设计原则:
    - Session 通过 (app_name, user_id, session_id) 唯一标识
    - get_session: 只获取，不存在返回 None
    - create_session: 显式创建
    - append_event: 原子操作追加事件
    
    这种分离使得:
    1. 行为可预测，没有隐式副作用
    2. 易于扩展到分布式存储（PostgreSQL、Redis 等）
    3. 不同 app 的 Session 相互隔离
    """
    
    def __init__(self):
        # key: (app_name, user_id, session_id)
        self._sessions: dict[tuple[str, str, str], Session] = {}
    
    # ==================== 获取（纯获取，不创建）====================
    
    async def get_session(
        self,
        app_name: str,
        user_id: str, 
        session_id: str
    ) -> Optional[Session]:
        """
        获取 Session
        
        Args:
            app_name: 应用名称
            user_id: 用户 ID
            session_id: 会话 ID
            
        Returns:
            Session 实例，不存在返回 None
        """
        key = (app_name, user_id, session_id)
        return self._sessions.get(key)
    
    def get_session_sync(
        self,
        app_name: str,
        user_id: str, 
        session_id: str
    ) -> Optional[Session]:
        """同步版本的获取 Session"""
        key = (app_name, user_id, session_id)
        return self._sessions.get(key)
    
    # ==================== 创建（显式创建）====================
    
    async def create_session(
        self,
        app_name: str,
        user_id: str,
        session_id: Optional[str] = None,
        state: Optional[dict[str, Any]] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> Session:
        """
        创建新 Session
        
        Args:
            app_name: 应用名称
            user_id: 用户 ID
            session_id: 会话 ID（可选，不提供则自动生成）
            state: 初始状态
            metadata: 元数据
            
        Returns:
            新创建的 Session
            
        Raises:
            ValueError: 如果 Session 已存在
        """
        session_id = session_id or str(uuid4())
        key = (app_name, user_id, session_id)
        
        if key in self._sessions:
            raise ValueError(f"Session already exists: {session_id}")
        
        session = Session(
            app_name=app_name,
            user_id=user_id,
            session_id=session_id,
            state=state or {},
            metadata=metadata or {},
        )
        self._sessions[key] = session
        return session
    
    def create_session_sync(
        self,
        app_name: str,
        user_id: str,
        session_id: Optional[str] = None,
        state: Optional[dict[str, Any]] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> Session:
        """同步版本的创建 Session"""
        session_id = session_id or str(uuid4())
        key = (app_name, user_id, session_id)
        
        if key in self._sessions:
            raise ValueError(f"Session already exists: {session_id}")
        
        session = Session(
            app_name=app_name,
            user_id=user_id,
            session_id=session_id,
            state=state or {},
            metadata=metadata or {},
        )
        self._sessions[key] = session
        return session
    
    # ==================== 追加事件（原子操作）====================
    
    async def append_event(
        self, 
        session: Session, 
        event: Event
    ) -> None:
        """
        追加单个事件到 Session（原子操作）
        
        这是核心的事件追加方法，而不是批量保存整个 Session。
        对于持久化存储，这里会是一个增量写入（如 INSERT INTO events）
        而不是全量更新（如 UPDATE session SET events = ...）
        
        Args:
            session: Session 实例
            event: 要追加的事件
        """
        session.add_event(event)
        # 内存存储不需要额外操作
        # 对于数据库存储，这里会是: INSERT INTO events (session_id, ...) VALUES (...)
    
    def append_event_sync(
        self, 
        session: Session, 
        event: Event
    ) -> None:
        """同步版本的追加事件"""
        session.add_event(event)
    
    # ==================== 删除 ====================
    
    async def delete_session(
        self,
        app_name: str,
        user_id: str, 
        session_id: str
    ) -> bool:
        """
        删除 Session
        
        Args:
            app_name: 应用名称
            user_id: 用户 ID
            session_id: 会话 ID
            
        Returns:
            是否成功删除
        """
        key = (app_name, user_id, session_id)
        if key in self._sessions:
            del self._sessions[key]
            return True
        return False
    
    def delete_session_sync(
        self,
        app_name: str,
        user_id: str, 
        session_id: str
    ) -> bool:
        """同步版本的删除 Session"""
        key = (app_name, user_id, session_id)
        if key in self._sessions:
            del self._sessions[key]
            return True
        return False
    
    # ==================== 列表查询 ====================
    
    async def list_sessions(
        self,
        app_name: str,
        user_id: str
    ) -> list[Session]:
        """
        列出用户在特定 app 下的所有 Session
        
        Args:
            app_name: 应用名称
            user_id: 用户 ID
            
        Returns:
            Session 列表
        """
        return [
            session 
            for (an, uid, _), session in self._sessions.items() 
            if an == app_name and uid == user_id
        ]
    
    def list_sessions_sync(
        self,
        app_name: str,
        user_id: str
    ) -> list[Session]:
        """同步版本的列出 Session"""
        return [
            session 
            for (an, uid, _), session in self._sessions.items() 
            if an == app_name and uid == user_id
        ]


# ==================== SQLiteSessionService ====================

class SQLiteSessionService:
    """
    SQLite 持久化的 Session 服务
    
    数据会保存到 SQLite 数据库，重启服务后仍然可用。
    
    使用示例:
        service = SQLiteSessionService("./sessions.db")
        
        # 创建 session
        session = await service.create_session("app", "user", "session_001")
        
        # 获取 session（重启后仍可获取）
        session = await service.get_session("app", "user", "session_001")
    """
    
    def __init__(self, db_path: str = "./sessions.db"):
        """
        初始化 SQLite Session 服务
        
        Args:
            db_path: 数据库文件路径
        """
        self._db_path = db_path
        self._lock = threading.Lock()
        
        # 内存缓存（减少数据库读取）
        self._cache: dict[tuple[str, str, str], Session] = {}
        
        # 初始化数据库
        self._init_db()
    
    def _init_db(self) -> None:
        """初始化数据库表"""
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        
        with sqlite3.connect(self._db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    app_name TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    events TEXT NOT NULL DEFAULT '[]',
                    metadata TEXT NOT NULL DEFAULT '{}',
                    state TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (app_name, user_id, session_id)
                )
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_user 
                ON sessions(app_name, user_id)
            """)
            conn.commit()
    
    def _session_to_row(self, session: Session) -> tuple:
        """Session 转数据库行"""
        return (
            session.app_name,
            session.user_id,
            session.session_id,
            json.dumps([e.to_dict() for e in session.events], ensure_ascii=False),
            json.dumps(session.metadata, ensure_ascii=False),
            json.dumps(session.state, ensure_ascii=False),
            datetime.now().isoformat(),
        )
    
    def _row_to_session(self, row: tuple) -> Session:
        """数据库行转 Session"""
        events_data = json.loads(row[3]) if row[3] else []
        return Session(
            app_name=row[0],
            user_id=row[1],
            session_id=row[2],
            events=[Event.from_dict(e) for e in events_data],
            metadata=json.loads(row[4]) if row[4] else {},
            state=json.loads(row[5]) if row[5] else {},
        )
    
    # ==================== 获取 ====================
    
    async def get_session(
        self,
        app_name: str,
        user_id: str, 
        session_id: str
    ) -> Optional[Session]:
        """获取 Session"""
        return self.get_session_sync(app_name, user_id, session_id)
    
    def get_session_sync(
        self,
        app_name: str,
        user_id: str, 
        session_id: str
    ) -> Optional[Session]:
        """同步获取 Session"""
        key = (app_name, user_id, session_id)
        
        # 先查缓存
        if key in self._cache:
            return self._cache[key]
        
        # 从数据库读取
        with self._lock:
            with sqlite3.connect(self._db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT app_name, user_id, session_id, events, metadata, state
                    FROM sessions
                    WHERE app_name = ? AND user_id = ? AND session_id = ?
                """, (app_name, user_id, session_id))
                
                row = cursor.fetchone()
                if row:
                    session = self._row_to_session(row)
                    self._cache[key] = session
                    return session
        
        return None
    
    # ==================== 创建 ====================
    
    async def create_session(
        self,
        app_name: str,
        user_id: str,
        session_id: Optional[str] = None,
        state: Optional[dict[str, Any]] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> Session:
        """创建新 Session"""
        return self.create_session_sync(app_name, user_id, session_id, state, metadata)
    
    def create_session_sync(
        self,
        app_name: str,
        user_id: str,
        session_id: Optional[str] = None,
        state: Optional[dict[str, Any]] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> Session:
        """同步创建 Session"""
        session_id = session_id or str(uuid4())
        key = (app_name, user_id, session_id)
        
        # 检查是否已存在
        existing = self.get_session_sync(app_name, user_id, session_id)
        if existing:
            raise ValueError(f"Session already exists: {session_id}")
        
        session = Session(
            app_name=app_name,
            user_id=user_id,
            session_id=session_id,
            state=state or {},
            metadata=metadata or {},
        )
        
        # 保存到数据库
        with self._lock:
            with sqlite3.connect(self._db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO sessions (app_name, user_id, session_id, events, metadata, state, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, self._session_to_row(session))
                conn.commit()
        
        # 更新缓存
        self._cache[key] = session
        return session
    
    # ==================== 追加事件 ====================
    
    async def append_event(
        self, 
        session: Session, 
        event: Event
    ) -> None:
        """追加事件"""
        self.append_event_sync(session, event)
    
    def append_event_sync(
        self, 
        session: Session, 
        event: Event
    ) -> None:
        """同步追加事件并持久化"""
        session.add_event(event)
        
        # 持久化到数据库
        key = (session.app_name, session.user_id, session.session_id)
        
        with self._lock:
            with sqlite3.connect(self._db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE sessions 
                    SET events = ?, updated_at = ?
                    WHERE app_name = ? AND user_id = ? AND session_id = ?
                """, (
                    json.dumps([e.to_dict() for e in session.events], ensure_ascii=False),
                    datetime.now().isoformat(),
                    session.app_name,
                    session.user_id,
                    session.session_id,
                ))
                conn.commit()
        
        # 更新缓存
        self._cache[key] = session
    
    # ==================== 保存（全量更新） ====================
    
    async def save_session(self, session: Session) -> None:
        """保存 Session（全量更新）"""
        self.save_session_sync(session)
    
    def save_session_sync(self, session: Session) -> None:
        """同步保存 Session"""
        key = (session.app_name, session.user_id, session.session_id)
        
        with self._lock:
            with sqlite3.connect(self._db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT OR REPLACE INTO sessions 
                    (app_name, user_id, session_id, events, metadata, state, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, self._session_to_row(session))
                conn.commit()
        
        # 更新缓存
        self._cache[key] = session
    
    # ==================== 删除 ====================
    
    async def delete_session(
        self,
        app_name: str,
        user_id: str, 
        session_id: str
    ) -> bool:
        """删除 Session"""
        return self.delete_session_sync(app_name, user_id, session_id)
    
    def delete_session_sync(
        self,
        app_name: str,
        user_id: str, 
        session_id: str
    ) -> bool:
        """同步删除 Session"""
        key = (app_name, user_id, session_id)
        
        with self._lock:
            with sqlite3.connect(self._db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    DELETE FROM sessions
                    WHERE app_name = ? AND user_id = ? AND session_id = ?
                """, (app_name, user_id, session_id))
                deleted = cursor.rowcount > 0
                conn.commit()
        
        # 清除缓存
        if key in self._cache:
            del self._cache[key]
        
        return deleted
    
    # ==================== 列表查询 ====================
    
    async def list_sessions(
        self,
        app_name: str,
        user_id: str
    ) -> list[Session]:
        """列出 Session"""
        return self.list_sessions_sync(app_name, user_id)
    
    def list_sessions_sync(
        self,
        app_name: str,
        user_id: str
    ) -> list[Session]:
        """同步列出 Session"""
        sessions = []
        
        with self._lock:
            with sqlite3.connect(self._db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT app_name, user_id, session_id, events, metadata, state
                    FROM sessions
                    WHERE app_name = ? AND user_id = ?
                    ORDER BY updated_at DESC
                """, (app_name, user_id))
                
                for row in cursor.fetchall():
                    session = self._row_to_session(row)
                    sessions.append(session)
                    
                    # 更新缓存
                    key = (session.app_name, session.user_id, session.session_id)
                    self._cache[key] = session
        
        return sessions
    
    # ==================== 兼容性属性 ====================
    
    @property
    def _sessions(self) -> dict[tuple[str, str, str], Session]:
        """
        兼容性属性 - 返回所有缓存的 sessions
        
        注意：这只返回缓存中的 sessions，可能不包含所有持久化的 sessions
        """
        return self._cache


# ==================== InvocationContext ====================

@dataclass
class InvocationContext:
    """
    单次调用的临时上下文
    
    核心设计理念:
    - InvocationContext 是短暂的，只存在于一次调用期间
    - 它持有所有执行需要的引用
    - 用于追踪和调试
    """
    
    # 追踪信息
    invocation_id: str = field(default_factory=lambda: str(uuid4()))
    trace_id: Optional[str] = None
    
    # 引用（运行时设置）
    agent: Optional['Agent'] = None
    session: Optional[Session] = None
    
    # 用户消息（简单字符串）
    user_message: str = ""
    
    # 运行配置
    run_config: dict[str, Any] = field(default_factory=dict)
    
    # 时间戳
    start_time: float = field(default_factory=time.time)
    
    @property
    def elapsed_time(self) -> float:
        """获取已用时间（秒）"""
        return time.time() - self.start_time
