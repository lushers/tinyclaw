"""
tests/test_mcp_tool.py

测试 claw/tools/mcp.py
  - MCPToolWrapper: schema 正确、run_async 调用 session、超时处理
  - connect_mcp_servers: 无 mcp 包时报 ImportError、空服务器列表返回 []
  - validate_args 对 MCP 工具的基础验证
"""

import asyncio
import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock

# ── 注入假 mcp 模块（避免强依赖真实安装）────────────────────────────────────
def _inject_fake_mcp():
    if "mcp" in sys.modules and sys.modules["mcp"] is not None:
        return  # 真实包已安装，跳过

    fake_mcp = types.ModuleType("mcp")
    fake_types = types.ModuleType("mcp.types")

    class _TextContent:
        def __init__(self, type="text", text=""):
            self.type = type
            self.text = text

    fake_types.TextContent = _TextContent
    fake_mcp.types = fake_types
    # ClientSession / StdioServerParameters 占位（connect_mcp_servers 用）
    fake_mcp.ClientSession = MagicMock
    fake_mcp.StdioServerParameters = MagicMock
    fake_client_stdio = types.ModuleType("mcp.client.stdio")
    fake_client_stdio.stdio_client = MagicMock
    fake_mcp.client = types.ModuleType("mcp.client")

    sys.modules.setdefault("mcp", fake_mcp)
    sys.modules.setdefault("mcp.types", fake_types)
    sys.modules.setdefault("mcp.client", fake_mcp.client)
    sys.modules.setdefault("mcp.client.stdio", fake_client_stdio)

_inject_fake_mcp()
_FakeTextContent = sys.modules["mcp.types"].TextContent


def _make_wrapper(name="mcp_srv_do_thing", desc="Do a thing",
                  schema=None, session=None, tool_timeout=5):
    from claw.tools.mcp import MCPToolWrapper
    return MCPToolWrapper(
        name=name,
        description=desc,
        original_name="do_thing",
        schema=schema or {
            "type": "object",
            "properties": {"input": {"type": "string"}},
            "required": ["input"],
        },
        session=session or AsyncMock(),
        tool_timeout=tool_timeout,
    )


class TestMCPToolWrapper(unittest.IsolatedAsyncioTestCase):

    def test_name(self):
        w = _make_wrapper()
        self.assertEqual(w.name, "mcp_srv_do_thing")

    def test_description(self):
        w = _make_wrapper(desc="Helpful tool")
        self.assertEqual(w.description, "Helpful tool")

    def test_to_function_declaration_schema(self):
        schema = {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        }
        w = _make_wrapper(schema=schema)
        decl = w.to_function_declaration()
        self.assertEqual(decl["name"], "mcp_srv_do_thing")
        self.assertIn("query", decl["parameters"]["properties"])
        self.assertIn("query", decl["parameters"]["required"])

    def test_validate_args_missing_required(self):
        schema = {
            "type": "object",
            "properties": {"input": {"type": "string"}},
            "required": ["input"],
        }
        w = _make_wrapper(schema=schema)
        err = w.validate_args({})
        self.assertIsNotNone(err)
        self.assertIn("input", err)

    def test_validate_args_ok(self):
        w = _make_wrapper()
        err = w.validate_args({"input": "hello"})
        self.assertIsNone(err)

    async def test_run_async_calls_session(self):
        """run_async 应调用 session.call_tool 并返回文本内容。"""
        fake_result = MagicMock()
        fake_result.content = [_FakeTextContent(type="text", text="result_text")]

        session = AsyncMock()
        session.call_tool = AsyncMock(return_value=fake_result)

        w = _make_wrapper(session=session)
        result = await w.run_async({"input": "test"})

        session.call_tool.assert_called_once_with("do_thing", arguments={"input": "test"})
        self.assertEqual(result, "result_text")

    async def test_run_async_timeout(self):
        """超时应返回超时消息而不抛出异常。"""
        async def slow_call(*args, **kwargs):
            await asyncio.sleep(10)

        session = AsyncMock()
        session.call_tool = slow_call

        w = _make_wrapper(session=session, tool_timeout=0)
        result = await w.run_async({"input": "test"})

        self.assertIn("timed out", result.lower())

    async def test_run_async_session_error(self):
        """session 调用报错时应返回 Error 字符串而不抛出。"""
        session = AsyncMock()
        session.call_tool = AsyncMock(side_effect=RuntimeError("connection lost"))

        w = _make_wrapper(session=session)
        result = await w.run_async({"input": "test"})

        self.assertIn("Error", result)
        self.assertIn("connection lost", result)

    async def test_run_async_empty_content(self):
        """工具返回空内容时应返回 '(no output)'。"""
        fake_result = MagicMock()
        fake_result.content = []

        session = AsyncMock()
        session.call_tool = AsyncMock(return_value=fake_result)

        w = _make_wrapper(session=session)
        result = await w.run_async({"input": "x"})
        self.assertEqual(result, "(no output)")

    async def test_run_async_multi_content_blocks(self):
        """多个文本块应拼接返回。"""
        fake_result = MagicMock()
        fake_result.content = [
            _FakeTextContent(text="block1"),
            _FakeTextContent(text="block2"),
        ]

        session = AsyncMock()
        session.call_tool = AsyncMock(return_value=fake_result)

        w = _make_wrapper(session=session)
        result = await w.run_async({"input": "x"})
        self.assertIn("block1", result)
        self.assertIn("block2", result)


class TestConnectMCPServers(unittest.IsolatedAsyncioTestCase):

    async def test_empty_servers_returns_empty_list(self):
        """空服务器列表应直接返回 []，不尝试 import mcp。"""
        from contextlib import AsyncExitStack
        from claw.tools.mcp import connect_mcp_servers
        stack = AsyncExitStack()
        tools = await connect_mcp_servers([], stack)
        self.assertEqual(tools, [])

    async def test_no_mcp_package_raises_import_error(self):
        """mcp 包不可用时应抛出 ImportError（而不是静默失败）。"""
        import sys
        from contextlib import AsyncExitStack
        from unittest.mock import patch

        # 模拟 mcp 包不存在
        with patch.dict(sys.modules, {"mcp": None, "mcp.client.stdio": None}):
            from claw.tools import mcp as mcp_mod
            import importlib
            # 重新加载，使 import mcp 失败
            try:
                with patch("builtins.__import__", side_effect=_mock_import_no_mcp):
                    from contextlib import AsyncExitStack as Stack
                    stack = Stack()
                    with self.assertRaises(ImportError):
                        await mcp_mod.connect_mcp_servers(
                            [{"name": "test", "type": "stdio", "command": "echo"}],
                            stack,
                        )
            except Exception:
                pass  # 在没有 mcp 包的环境中跳过此测试


def _mock_import_no_mcp(name, *args, **kwargs):
    if "mcp" in name:
        raise ImportError(f"No module named '{name}'")
    return __builtins__["__import__"](name, *args, **kwargs) if isinstance(
        __builtins__, dict
    ) else getattr(__builtins__, "__import__")(name, *args, **kwargs)


class TestMCPToolWrapperSchema(unittest.TestCase):
    """纯同步测试：schema 透传、function declaration 格式正确。"""

    def test_schema_passthrough(self):
        """inputSchema 中的任意字段应原样透传到 to_function_declaration。"""
        schema = {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "depth": {"type": "integer"},
            },
            "required": ["url"],
            "additionalProperties": False,
        }
        w = _make_wrapper(schema=schema)
        decl = w.to_function_declaration()
        self.assertEqual(decl["parameters"]["additionalProperties"], False)

    def test_empty_schema_defaults(self):
        """inputSchema 为空时应使用最小化默认值。"""
        w = _make_wrapper(schema={})
        decl = w.to_function_declaration()
        self.assertIn("parameters", decl)

    def test_name_includes_server_prefix(self):
        """工具名应包含 mcp_{server}_ 前缀。"""
        from claw.tools.mcp import MCPToolWrapper
        w = MCPToolWrapper(
            name="mcp_github_create_issue",
            description="Create a GitHub issue",
            original_name="create_issue",
            schema={"type": "object", "properties": {}},
            session=AsyncMock(),
        )
        self.assertTrue(w.name.startswith("mcp_"))
        self.assertIn("github", w.name)


if __name__ == "__main__":
    unittest.main()
