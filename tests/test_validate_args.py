"""
tests/test_validate_args.py

测试 tiny_adk/tools.py BaseTool.validate_args()
  - 必填参数缺失
  - 类型错误
  - 验证通过
  - validate_args 与工具调用链集成（simple_flow 里的验证触发）
"""

import unittest
from tiny_adk import BaseTool


class _EchoTool(BaseTool):
    """测试用工具：接受 name(string, required) 和 count(integer, optional)。"""

    name: str = "echo"
    description: str = "test tool"

    async def run_async(self, args: dict, context=None) -> str:
        return f"echo:{args.get('name')} x{args.get('count', 1)}"

    def to_function_declaration(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Name to echo"},
                    "count": {"type": "integer", "description": "Repeat count"},
                },
                "required": ["name"],
            },
        }


class TestValidateArgs(unittest.TestCase):

    def setUp(self):
        self.tool = _EchoTool()

    # ── 通过场景 ──────────────────────────────────────────────────────────────

    def test_valid_required_only(self):
        result = self.tool.validate_args({"name": "alice"})
        self.assertIsNone(result)

    def test_valid_all_params(self):
        result = self.tool.validate_args({"name": "bob", "count": 3})
        self.assertIsNone(result)

    def test_valid_extra_param_ignored(self):
        """未在 schema 中定义的额外参数不应导致验证失败。"""
        result = self.tool.validate_args({"name": "carol", "extra": "ignored"})
        self.assertIsNone(result)

    # ── 缺失必填参数 ──────────────────────────────────────────────────────────

    def test_missing_required(self):
        result = self.tool.validate_args({})
        self.assertIsNotNone(result)
        self.assertIn("name", result)

    def test_none_value_for_required(self):
        result = self.tool.validate_args({"name": None})
        self.assertIsNotNone(result)

    # ── 类型错误 ──────────────────────────────────────────────────────────────

    def test_wrong_type_string_for_integer(self):
        result = self.tool.validate_args({"name": "ok", "count": "five"})
        self.assertIsNotNone(result)
        self.assertIn("count", result)

    def test_wrong_type_int_for_string(self):
        result = self.tool.validate_args({"name": 123})
        self.assertIsNotNone(result)
        self.assertIn("name", result)

    # ── int 也是 number 的子类型 ──────────────────────────────────────────────

    def test_int_accepted_as_number(self):
        """integer 参数传入 int 应通过（Python int 是 int）。"""
        result = self.tool.validate_args({"name": "x", "count": 5})
        self.assertIsNone(result)

    # ── None 值的可选参数不触发类型检查 ──────────────────────────────────────

    def test_none_optional_ok(self):
        result = self.tool.validate_args({"name": "x", "count": None})
        self.assertIsNone(result)

    # ── 真实内置工具的 validate_args ─────────────────────────────────────────

    def test_web_search_missing_query(self):
        from claw.tools.builtin.web_tools import web_search
        err = web_search.validate_args({})
        self.assertIsNotNone(err)
        self.assertIn("query", err)

    def test_web_search_valid(self):
        from claw.tools.builtin.web_tools import web_search
        err = web_search.validate_args({"query": "hello"})
        self.assertIsNone(err)

    def test_edit_file_missing_params(self):
        from claw.tools.builtin.file_tools import edit_file
        err = edit_file.validate_args({"path": "f.py"})
        self.assertIsNotNone(err)
        # old_string 或 new_string 缺失
        self.assertTrue("old_string" in err or "new_string" in err)

    def test_bash_missing_command(self):
        from claw.tools.builtin.bash_tool import bash
        err = bash.validate_args({})
        self.assertIsNotNone(err)
        self.assertIn("command", err)


if __name__ == "__main__":
    unittest.main()
