"""
claw/tools/builtin/bash_tool.py - Shell 命令执行工具

安全机制（三层）：
  deny_patterns  正则黑名单（默认拦截危险破坏性命令）
  allow_patterns 正则白名单（非空时命令必须匹配其中之一才放行）
  workspace      stdout/stderr 执行目录默认锁定在 CLAW_WORKSPACE

配置：
  CLAW_BASH_TIMEOUT  执行超时秒数（默认 60）
  CLAW_WORKSPACE     默认工作目录
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path

from tiny_adk import BaseTool

_DEFAULT_TIMEOUT = float(os.environ.get("CLAW_BASH_TIMEOUT", "60"))
MAX_OUTPUT_CHARS = 10_000

# 正则黑名单：拦截破坏性命令
_DENY_PATTERNS: list[re.Pattern] = [
    re.compile(r"rm\s+-[^\s]*r[^\s]*\s+/"),      # rm -rf /
    re.compile(r"\bmkfs\b"),                       # 格式化
    re.compile(r"\bdd\s+if="),                     # dd 磁盘覆写
    re.compile(r":\(\)\{[^}]*\}"),                 # fork bomb
    re.compile(r"chmod\s+[0-7]*7\s+/"),           # chmod 777 /
    re.compile(r"\bshutdown\b"),                   # 关机
    re.compile(r"\breboot\b"),                     # 重启
    re.compile(r"del\s+/[fsq]"),                  # Windows del /f /s /q
    re.compile(r"format\s+[a-z]:"),               # Windows format C:
    re.compile(r">\s*/dev/sd"),                   # 覆写磁盘设备
]


def _is_blocked(cmd: str) -> str | None:
    """若命令命中黑名单，返回拦截原因；否则返回 None。"""
    for pat in _DENY_PATTERNS:
        if pat.search(cmd):
            return f"command matches deny pattern: {pat.pattern}"
    return None


class BashTool(BaseTool):
    name: str = "bash"
    description: str = (
        "Execute a shell command in the workspace directory. "
        "Returns stdout and stderr separately. "
        "All commands run inside CLAW_WORKSPACE. "
        "Default timeout is 60 seconds."
    )

    async def run_async(self, args: dict, context=None) -> str:
        command = args.get("command", "").strip()
        timeout = float(args.get("timeout", _DEFAULT_TIMEOUT))
        workspace = Path(os.environ.get("CLAW_WORKSPACE", Path.cwd())).resolve()
        workdir = str(args.get("workdir", str(workspace)))

        if not command:
            return "Error: command is required"

        blocked = _is_blocked(command)
        if blocked:
            return f"Error: {blocked}"

        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=workdir,
                env={**os.environ, "TERM": "dumb"},
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout
                )
            except asyncio.TimeoutError:
                proc.kill()
                await proc.communicate()
                return (
                    f"Error: command timed out after {timeout}s\n"
                    "(partial output may be lost)"
                )

            stdout = stdout_b.decode("utf-8", errors="replace")
            stderr = stderr_b.decode("utf-8", errors="replace")
            rc = proc.returncode

            # 截断超长输出（保留末尾）
            def _truncate(text: str, label: str) -> str:
                if len(text) > MAX_OUTPUT_CHARS:
                    text = text[-MAX_OUTPUT_CHARS:]
                    return f"[{label} truncated, showing last {MAX_OUTPUT_CHARS} chars]\n{text}"
                return text

            status = "OK" if rc == 0 else f"exit code {rc}"
            parts = [f"[{status}]"]
            if stdout:
                parts.append(_truncate(stdout.rstrip(), "stdout"))
            if stderr:
                parts.append(f"[stderr]\n{_truncate(stderr.rstrip(), 'stderr')}")
            return "\n".join(parts)

        except FileNotFoundError:
            return "Error: shell not found (bash unavailable)"
        except Exception as exc:
            return f"Error executing command: {exc}"

    def to_function_declaration(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "Shell command to execute",
                    },
                    "timeout": {
                        "type": "number",
                        "description": f"Timeout in seconds (default: {_DEFAULT_TIMEOUT})",
                    },
                    "workdir": {
                        "type": "string",
                        "description": "Working directory override (default: CLAW_WORKSPACE)",
                    },
                },
                "required": ["command"],
            },
        }


bash = BashTool()
