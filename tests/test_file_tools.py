"""
tests/test_file_tools.py

测试 claw/tools/builtin/file_tools.py
  - EditFileTool: 正常替换、找不到时的 difflib 提示、多处匹配报错
  - ReadFileTool: 正常读取、行范围、不存在文件
  - WriteFileTool: 正常写入、创建父目录
  - ListFilesTool: 列出目录、glob 过滤
  - _safe_path: 路径穿越防护
"""

import os
import tempfile
import unittest
from pathlib import Path


def _set_workspace(path: str):
    os.environ["CLAW_WORKSPACE"] = path


class TestEditFileTool(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        _set_workspace(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    # ── 正常替换 ──────────────────────────────────────────────────────────────

    async def test_replace_success(self):
        from claw.tools.builtin.file_tools import edit_file
        p = Path(self.tmp.name) / "hello.py"
        p.write_text("def foo():\n    pass\n")

        result = await edit_file.run_async({
            "path": "hello.py",
            "old_string": "def foo():\n    pass",
            "new_string": "def foo():\n    return 42",
        })

        self.assertIn("OK", result)
        self.assertIn("return 42", p.read_text())

    # ── 多处匹配应报错 ────────────────────────────────────────────────────────

    async def test_replace_ambiguous(self):
        from claw.tools.builtin.file_tools import edit_file
        p = Path(self.tmp.name) / "dup.py"
        p.write_text("pass\npass\n")

        result = await edit_file.run_async({
            "path": "dup.py",
            "old_string": "pass",
            "new_string": "return",
        })

        self.assertIn("Error", result)
        self.assertIn("2", result)  # "matches 2 locations"

    # ── 找不到时给出 difflib 提示 ─────────────────────────────────────────────

    async def test_not_found_shows_diff_hint(self):
        from claw.tools.builtin.file_tools import edit_file
        p = Path(self.tmp.name) / "code.py"
        p.write_text("def calculate(x):\n    return x * 2\n")

        result = await edit_file.run_async({
            "path": "code.py",
            "old_string": "def compute(x):\n    return x * 2",  # 略有不同
            "new_string": "def compute(x):\n    return x * 3",
        })

        self.assertIn("Error", result)
        # 有 difflib 相似提示或明确说明找不到
        self.assertTrue(
            "closest" in result.lower() or "not found" in result.lower()
        )

    # ── _not_found_message 静态方法直接测试 ──────────────────────────────────

    def test_not_found_message_with_similar(self):
        from claw.tools.builtin.file_tools import EditFileTool
        content = "def foo(x):\n    return x + 1\n"
        old = "def foo(x):\n    return x + 2\n"  # 只有最后一行不同
        msg = EditFileTool._not_found_message(old, content, "test.py")

        self.assertIn("Error", msg)
        # 相似度高应触发 diff 展示
        self.assertIn("closest", msg.lower())

    def test_not_found_message_no_similar(self):
        from claw.tools.builtin.file_tools import EditFileTool
        content = "x = 1\n"
        old = "completely_different_function_xyz()\n"
        msg = EditFileTool._not_found_message(old, content, "test.py")

        self.assertIn("Error", msg)
        self.assertIn("not found", msg.lower())

    # ── 文件不存在 ────────────────────────────────────────────────────────────

    async def test_file_not_found(self):
        from claw.tools.builtin.file_tools import edit_file
        result = await edit_file.run_async({
            "path": "nonexistent.py",
            "old_string": "x",
            "new_string": "y",
        })
        self.assertIn("Error", result)

    # ── 缺少必要参数 ──────────────────────────────────────────────────────────

    async def test_missing_path(self):
        from claw.tools.builtin.file_tools import edit_file
        result = await edit_file.run_async({"old_string": "x", "new_string": "y"})
        self.assertIn("Error", result)
        self.assertIn("path", result)


class TestReadFileTool(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        _set_workspace(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    async def test_read_full(self):
        from claw.tools.builtin.file_tools import read_file
        p = Path(self.tmp.name) / "readme.txt"
        p.write_text("line1\nline2\nline3\n")

        result = await read_file.run_async({"path": "readme.txt"})
        self.assertIn("line1", result)
        self.assertIn("line3", result)

    async def test_read_line_range(self):
        from claw.tools.builtin.file_tools import read_file
        p = Path(self.tmp.name) / "nums.txt"
        p.write_text("a\nb\nc\nd\ne\n")

        result = await read_file.run_async({
            "path": "nums.txt",
            "start_line": 2,
            "end_line": 3,
        })
        self.assertIn("b", result)
        self.assertIn("c", result)
        self.assertNotIn("a", result)
        self.assertNotIn("d", result)

    async def test_read_not_exists(self):
        from claw.tools.builtin.file_tools import read_file
        result = await read_file.run_async({"path": "no_such_file.txt"})
        self.assertIn("Error", result)

    async def test_path_traversal_blocked(self):
        from claw.tools.builtin.file_tools import read_file
        result = await read_file.run_async({"path": "../../etc/passwd"})
        self.assertIn("Error", result)


class TestWriteFileTool(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        _set_workspace(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    async def test_write_new_file(self):
        from claw.tools.builtin.file_tools import write_file
        result = await write_file.run_async({
            "path": "output.txt",
            "content": "hello world",
        })
        self.assertIn("OK", result)
        self.assertEqual(
            (Path(self.tmp.name) / "output.txt").read_text(), "hello world"
        )

    async def test_write_creates_parent_dirs(self):
        from claw.tools.builtin.file_tools import write_file
        result = await write_file.run_async({
            "path": "subdir/deep/file.txt",
            "content": "nested",
        })
        self.assertIn("OK", result)
        self.assertTrue((Path(self.tmp.name) / "subdir" / "deep" / "file.txt").exists())

    async def test_write_missing_path(self):
        from claw.tools.builtin.file_tools import write_file
        result = await write_file.run_async({"content": "x"})
        self.assertIn("Error", result)


class TestListFilesTool(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        _set_workspace(self.tmp.name)
        (Path(self.tmp.name) / "a.py").write_text("")
        (Path(self.tmp.name) / "b.txt").write_text("")
        (Path(self.tmp.name) / "sub").mkdir()
        (Path(self.tmp.name) / "sub" / "c.py").write_text("")

    def tearDown(self):
        self.tmp.cleanup()

    async def test_list_root(self):
        from claw.tools.builtin.file_tools import list_files
        result = await list_files.run_async({"path": "."})
        self.assertIn("a.py", result)
        self.assertIn("b.txt", result)

    async def test_list_glob_filter(self):
        from claw.tools.builtin.file_tools import list_files
        result = await list_files.run_async({"path": ".", "pattern": "*.py"})
        self.assertIn("a.py", result)
        self.assertNotIn("b.txt", result)

    async def test_list_recursive(self):
        from claw.tools.builtin.file_tools import list_files
        result = await list_files.run_async({
            "path": ".", "pattern": "*.py", "recursive": True
        })
        self.assertIn("c.py", result)


if __name__ == "__main__":
    unittest.main()
