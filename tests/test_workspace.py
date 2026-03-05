"""
tests/test_workspace.py

测试工作空间概念（CLAW_WORKSPACE 统一约束）
  - 文件工具路径限制在 workspace 内
  - bash 工具默认在 workspace 目录执行
  - 路径穿越（../）被拦截
  - workspace 目录不存在时文件操作失败（不自动跑到 /）
  - SkillsLoader 尊重 workspace 路径
"""

import os
import tempfile
import unittest
from pathlib import Path


def _set_ws(path: str):
    os.environ["CLAW_WORKSPACE"] = path


class TestFileToolsWorkspace(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        _set_ws(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    async def test_write_inside_workspace(self):
        from claw.tools.builtin.file_tools import write_file
        result = await write_file.run_async({
            "path": "data/result.txt",
            "content": "ok",
        })
        self.assertIn("OK", result)
        self.assertTrue((Path(self.tmp.name) / "data" / "result.txt").exists())

    async def test_read_outside_workspace_blocked(self):
        from claw.tools.builtin.file_tools import read_file
        result = await read_file.run_async({"path": "../../etc/hosts"})
        self.assertIn("Error", result)

    async def test_write_outside_workspace_blocked(self):
        from claw.tools.builtin.file_tools import write_file
        result = await write_file.run_async({
            "path": "../outside.txt",
            "content": "should not be written",
        })
        self.assertIn("Error", result)
        self.assertFalse(
            (Path(self.tmp.name).parent / "outside.txt").exists()
        )

    async def test_edit_outside_workspace_blocked(self):
        from claw.tools.builtin.file_tools import edit_file
        result = await edit_file.run_async({
            "path": "../../tmp/evil.py",
            "old_string": "x",
            "new_string": "y",
        })
        self.assertIn("Error", result)

    async def test_list_files_outside_workspace_blocked(self):
        from claw.tools.builtin.file_tools import list_files
        result = await list_files.run_async({"path": "../../"})
        self.assertIn("Error", result)

    async def test_absolute_path_blocked(self):
        """绝对路径（不在 workspace 内）应被拦截。"""
        from claw.tools.builtin.file_tools import read_file
        result = await read_file.run_async({"path": "/etc/passwd"})
        self.assertIn("Error", result)

    async def test_workspace_changes_with_env(self):
        """切换 CLAW_WORKSPACE 后工具应使用新目录。"""
        from claw.tools.builtin.file_tools import write_file, read_file

        with tempfile.TemporaryDirectory() as ws2:
            _set_ws(ws2)
            await write_file.run_async({"path": "test.txt", "content": "ws2"})
            result = await read_file.run_async({"path": "test.txt"})
            self.assertIn("ws2", result)

        # 恢复
        _set_ws(self.tmp.name)


class TestBashToolWorkspace(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        _set_ws(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    async def test_bash_runs_in_workspace(self):
        from claw.tools.builtin.bash_tool import bash
        result = await bash.run_async({"command": "pwd"})
        self.assertIn(self.tmp.name, result)

    async def test_bash_creates_file_in_workspace(self):
        from claw.tools.builtin.bash_tool import bash
        await bash.run_async({"command": "touch bash_created.txt"})
        self.assertTrue((Path(self.tmp.name) / "bash_created.txt").exists())

    async def test_bash_custom_workdir(self):
        """workdir 参数可以覆盖默认 workspace（只要在系统内合法）。"""
        from claw.tools.builtin.bash_tool import bash
        result = await bash.run_async({
            "command": "pwd",
            "workdir": "/tmp",
        })
        self.assertIn("/tmp", result)


class TestSkillsLoaderWorkspace(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_user_skills_dir_in_workspace(self):
        from claw.skills.loader import SkillsLoader
        loader = SkillsLoader(workspace=self.ws)
        self.assertEqual(loader._user_dir, self.ws / "skills")

    def test_no_user_skills_only_builtin(self):
        """workspace 没有 skills 目录时，仅加载内置 skills。"""
        from claw.skills.loader import SkillsLoader
        loader = SkillsLoader(workspace=self.ws)
        skills = loader.list_skills()
        # 内置 skills 仍应存在
        self.assertGreater(len(skills), 0)


if __name__ == "__main__":
    unittest.main()
