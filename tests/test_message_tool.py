"""
tests/test_message_tool.py

测试 claw/tools/builtin/message_tool.py
  - 正常发送：回调被调用、消息内容正确
  - 未注入回调时返回 Error
  - ContextVar 隔离：不同 asyncio Task 回调互不干扰
  - 空 content 返回 Error
  - validate_args 集成
"""

import asyncio
import unittest

from claw.tools.builtin.message_tool import (
    message,
    set_reply_fn,
    _active_reply_fn,
)


class TestMessageTool(unittest.IsolatedAsyncioTestCase):

    # ── 正常发送 ──────────────────────────────────────────────────────────────

    async def test_send_calls_callback(self):
        received = []

        async def cb(text):
            received.append(text)

        token = set_reply_fn(cb)
        try:
            result = await message.run_async({"content": "hello from agent"})
        finally:
            _active_reply_fn.reset(token)

        self.assertEqual(result, "OK: message sent")
        self.assertEqual(received, ["hello from agent"])

    async def test_send_exact_content(self):
        received = []

        async def cb(text):
            received.append(text)

        token = set_reply_fn(cb)
        try:
            await message.run_async({"content": "progress: 50%"})
        finally:
            _active_reply_fn.reset(token)

        self.assertEqual(received[0], "progress: 50%")

    # ── 无回调 ────────────────────────────────────────────────────────────────

    async def test_no_callback_returns_error(self):
        # 确保没有回调
        _active_reply_fn.set(None)
        result = await message.run_async({"content": "test"})
        self.assertIn("Error", result)

    # ── 空 content ───────────────────────────────────────────────────────────

    async def test_empty_content_error(self):
        received = []

        async def cb(text):
            received.append(text)

        token = set_reply_fn(cb)
        try:
            result = await message.run_async({"content": ""})
        finally:
            _active_reply_fn.reset(token)

        self.assertIn("Error", result)
        self.assertEqual(received, [])  # 回调不应被调用

    async def test_whitespace_only_content_error(self):
        received = []

        async def cb(text):
            received.append(text)

        token = set_reply_fn(cb)
        try:
            result = await message.run_async({"content": "   "})
        finally:
            _active_reply_fn.reset(token)

        self.assertIn("Error", result)

    # ── ContextVar 隔离（不同 Task 不互相污染）────────────────────────────────

    async def test_contextvar_isolation_between_tasks(self):
        """两个并发 Task 各自注入不同回调，不应互相干扰。"""
        log_a = []
        log_b = []

        async def task_a():
            async def cb(t):
                log_a.append(t)

            token = set_reply_fn(cb)
            await asyncio.sleep(0.01)  # 让 task_b 有机会运行
            await message.run_async({"content": "from_a"})
            _active_reply_fn.reset(token)

        async def task_b():
            async def cb(t):
                log_b.append(t)

            token = set_reply_fn(cb)
            await asyncio.sleep(0.005)
            await message.run_async({"content": "from_b"})
            _active_reply_fn.reset(token)

        await asyncio.gather(task_a(), task_b())

        self.assertEqual(log_a, ["from_a"])
        self.assertEqual(log_b, ["from_b"])

    # ── validate_args ─────────────────────────────────────────────────────────

    def test_validate_missing_content(self):
        err = message.validate_args({})
        self.assertIsNotNone(err)
        self.assertIn("content", err)

    def test_validate_ok(self):
        err = message.validate_args({"content": "hi"})
        self.assertIsNone(err)

    # ── to_function_declaration schema ───────────────────────────────────────

    def test_schema_has_content_required(self):
        decl = message.to_function_declaration()
        params = decl["parameters"]
        self.assertIn("content", params["properties"])
        self.assertIn("content", params["required"])


if __name__ == "__main__":
    unittest.main()
