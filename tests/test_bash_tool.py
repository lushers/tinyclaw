"""
tests/test_bash_tool.py

测试 claw/tools/builtin/bash_tool.py
  - _is_blocked: 黑名单过滤（危险命令 / 安全命令）
  - run_async: 正常执行、stdout/stderr 分离、超时、缺参数
"""

import os
import tempfile
import unittest
from pathlib import Path


class TestBashBlocking(unittest.TestCase):
    """_is_blocked 纯同步测试，无需文件系统。"""

    def _blocked(self, cmd):
        from claw.tools.builtin.bash_tool import _is_blocked
        return _is_blocked(cmd)

    # ── 应被拦截的命令 ────────────────────────────────────────────────────────

    def test_rm_rf_root(self):
        self.assertIsNotNone(self._blocked("rm -rf /"))

    def test_rm_rf_home(self):
        self.assertIsNotNone(self._blocked("rm -rf /home"))

    def test_mkfs(self):
        self.assertIsNotNone(self._blocked("mkfs.ext4 /dev/sda1"))

    def test_dd_overwrite(self):
        self.assertIsNotNone(self._blocked("dd if=/dev/zero of=/dev/sda"))

    def test_fork_bomb(self):
        self.assertIsNotNone(self._blocked(":(){ :|:& };:"))

    def test_shutdown(self):
        self.assertIsNotNone(self._blocked("shutdown -h now"))

    def test_reboot(self):
        self.assertIsNotNone(self._blocked("reboot"))

    def test_overwrite_disk_device(self):
        self.assertIsNotNone(self._blocked("cat file > /dev/sda"))

    # ── 不应被拦截的命令 ──────────────────────────────────────────────────────

    def test_ls(self):
        self.assertIsNone(self._blocked("ls -la"))

    def test_python(self):
        self.assertIsNone(self._blocked("python script.py"))

    def test_echo(self):
        self.assertIsNone(self._blocked("echo hello world"))

    def test_git_status(self):
        self.assertIsNone(self._blocked("git status"))

    def test_rm_single_file(self):
        # 删除单个普通文件不应被拦截（无 -r 且不是 /）
        self.assertIsNone(self._blocked("rm file.txt"))


class TestBashToolExecution(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["CLAW_WORKSPACE"] = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    # ── 正常执行 ──────────────────────────────────────────────────────────────

    async def test_echo_stdout(self):
        from claw.tools.builtin.bash_tool import bash
        result = await bash.run_async({"command": "echo hello"})
        self.assertIn("[OK]", result)
        self.assertIn("hello", result)

    async def test_exit_code_nonzero(self):
        from claw.tools.builtin.bash_tool import bash
        result = await bash.run_async({"command": "exit 1"})
        self.assertIn("exit code 1", result)

    # ── stderr 单独标记 ───────────────────────────────────────────────────────

    async def test_stderr_labeled(self):
        from claw.tools.builtin.bash_tool import bash
        result = await bash.run_async({"command": "echo err_msg >&2"})
        self.assertIn("[stderr]", result)
        self.assertIn("err_msg", result)

    async def test_stdout_and_stderr_both_captured(self):
        from claw.tools.builtin.bash_tool import bash
        result = await bash.run_async({
            "command": "echo out_line; echo err_line >&2"
        })
        self.assertIn("out_line", result)
        self.assertIn("err_line", result)

    # ── 超时 ──────────────────────────────────────────────────────────────────

    async def test_timeout(self):
        from claw.tools.builtin.bash_tool import bash
        result = await bash.run_async({
            "command": "sleep 10",
            "timeout": 0.2,
        })
        self.assertIn("timed out", result.lower())

    # ── 缺少 command 参数 ────────────────────────────────────────────────────

    async def test_missing_command(self):
        from claw.tools.builtin.bash_tool import bash
        result = await bash.run_async({})
        self.assertIn("Error", result)

    # ── 危险命令被拦截 ────────────────────────────────────────────────────────

    async def test_blocked_command_not_executed(self):
        from claw.tools.builtin.bash_tool import bash
        result = await bash.run_async({"command": "shutdown -h now"})
        self.assertIn("Error", result)
        self.assertNotIn("[OK]", result)

    # ── workdir 默认为 workspace ──────────────────────────────────────────────

    async def test_default_workdir_is_workspace(self):
        from claw.tools.builtin.bash_tool import bash
        result = await bash.run_async({"command": "pwd"})
        self.assertIn(self.tmp.name, result)


if __name__ == "__main__":
    unittest.main()
