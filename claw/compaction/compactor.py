"""
claw/compaction/compactor.py - 会话历史压缩

对应 OpenClaw src/agents/pi-embedded-runner/compact.ts
当 session 历史超过模型上下文窗口时触发，支持两种策略：
  truncate  - 截断最早事件（快速、有损）
  summarize - 用 LLM 摘要旧事件（慢、语义保留）
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Literal, Optional

if TYPE_CHECKING:
    from tiny_adk import BaseLlm, Session

logger = logging.getLogger(__name__)

CompactionStrategy = Literal["truncate", "summarize"]

# 压缩后保留的最近事件数
DEFAULT_KEEP_RECENT = 30


class SessionCompactor:
    """
    会话历史压缩器。

    用法：
        compactor = SessionCompactor(strategy="summarize", keep_recent=20)
        compacted = await compactor.compact(session, llm)
    """

    def __init__(
        self,
        strategy: CompactionStrategy = "truncate",
        keep_recent: int = DEFAULT_KEEP_RECENT,
    ) -> None:
        self.strategy = strategy
        self.keep_recent = keep_recent

    async def compact(
        self,
        session: Session,
        llm: Optional[BaseLlm] = None,
    ) -> bool:
        """
        压缩 session 历史。返回 True 表示实际执行了压缩。
        对应 OpenClaw compactEmbeddedPiSessionDirect。
        """
        if len(session.events) <= self.keep_recent:
            return False

        if self.strategy == "summarize" and llm is not None:
            return await self._summarize(session, llm)
        return self._truncate(session)

    # ==================== 策略实现 ====================

    def _truncate(self, session: Session) -> bool:
        """截断：保留最近 keep_recent 条事件。"""
        original = len(session.events)
        session.events = session.events[original - self.keep_recent:]
        logger.info(
            f"[Compactor] truncate {session.session_id}: "
            f"{original} → {len(session.events)} events"
        )
        return True

    async def _summarize(self, session: Session, llm: BaseLlm) -> bool:
        """
        LLM 摘要：用摘要替换旧事件，保留最近 keep_recent 条原始事件。
        摘要作为 system 级合成消息插在历史最前面。
        """
        from tiny_adk import Event, EventType, LlmRequest

        split_at = len(session.events) - self.keep_recent
        old_events = session.events[:split_at]
        recent_events = session.events[split_at:]

        # 构建摘要材料（只取 user/assistant 轮次）
        history_lines = [
            f"[{e.event_type.value}] {str(e.content)[:300]}"
            for e in old_events
            if e.event_type.value in ("user_message", "model_response")
        ]
        if not history_lines:
            return self._truncate(session)

        req = LlmRequest(model=llm.model, max_tokens=600)
        req.add_message("system", "Summarize the following conversation history in 3-5 concise sentences.")
        req.add_message("user", "\n".join(history_lines))

        summary = ""
        try:
            async for resp in llm.generate_async(req, stream=False):
                if not resp.partial:
                    summary = resp.content or ""
                    break
        except Exception as e:
            logger.warning(f"[Compactor] LLM summarize failed ({e}), falling back to truncate")
            return self._truncate(session)

        if not summary:
            return self._truncate(session)

        summary_event = Event(
            event_type=EventType.MODEL_RESPONSE,
            content=f"[Earlier conversation summary: {summary}]",
            author="__compactor__",
            metadata={"compacted": True, "original_count": split_at},
        )
        session.events = [summary_event, *recent_events]
        logger.info(
            f"[Compactor] summarized {session.session_id}: "
            f"{len(old_events) + len(recent_events)} → {len(session.events)} events"
        )
        return True
