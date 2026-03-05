"""
claw/tools/builtin/message_tool.py - 主动消息工具

允许 LLM 在处理流程中主动向当前会话发送消息，而不必等到最终回复。
典型场景：
  - 发送中间进度通知
  - 任务完成后主动推送结果
  - 多轮工具调用中的进度反馈

工作原理：
  Dispatcher 在每次处理入站消息前通过 set_reply_fn() 注入一个异步发送回调，
  MessageTool 通过 ContextVar 获取该回调并调用，无需修改 Agent/Runner 签名。
"""

from __future__ import annotations

import contextvars
from typing import Awaitable, Callable, Optional

from tiny_adk import BaseTool

# ContextVar：由 Dispatcher 在每次消息处理前注入
_active_reply_fn: contextvars.ContextVar[
    Optional[Callable[[str], Awaitable[None]]]
] = contextvars.ContextVar("_claw_reply_fn", default=None)


def set_reply_fn(
    fn: Callable[[str], Awaitable[None]],
) -> contextvars.Token:
    """注入当前 Task 的回复函数，返回 Token 用于后续 reset。"""
    return _active_reply_fn.set(fn)


class MessageTool(BaseTool):
    name: str = "message"
    description: str = (
        "Send a message to the current conversation. "
        "Use this to proactively push progress updates or intermediate results "
        "without waiting for the final reply."
    )

    async def run_async(self, args: dict, context=None) -> str:
        content = args.get("content", "").strip()
        if not content:
            return "Error: content is required"

        fn = _active_reply_fn.get()
        if fn is None:
            return "Error: no active reply channel (message tool not available outside gateway)"

        try:
            await fn(content)
            return "OK: message sent"
        except Exception as exc:
            return f"Error sending message: {exc}"

    def to_function_declaration(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "description": "Message content to send to the conversation",
                    },
                },
                "required": ["content"],
            },
        }


message = MessageTool()
