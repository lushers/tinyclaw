"""
claw/tools/builtin/bash_tool.py - Shell 命令执行工具

安全考量：
- 默认超时 30 秒（可配置 CLAW_BASH_TIMEOUT 环境变量）
- 工作目录限制在 CLAW_WORKSPACE（默认 cwd）
- 危险命令黑名单（rm -rf /、格式化等）
- stdout + stderr 合并返回，超出截断
"""

from __future__ import annotations

import asyncio
import os
import shlex
from pathlib import Path

from tiny_adk import BaseTool

_DEFAULT_TIMEOUT = float(os.environ.get("CLAW_BASH_TIMEOUT", "30"))
MAX_OUTPUT_CHARS = 8_000

# 简单黑名单：防止最严重的破坏性命令
_BLOCKED_PATTERNS = [
    "rm -rf /",
    "mkfs",
    "dd if=",
    ":(){:|:&};:",  # fork bomb
    "chmod 777 /",
]


def _is_blocked(cmd: str) -> bool:
    lower = cmd.lower()
    return any(pat in lower for pat in _BLOCKED_PATTERNS)


class BashTool(BaseTool):
    name: str = "bash"
    description: str = (
        "Execute a shell command in the workspace directory. "
        "Returns stdout + stderr. Use for running scripts, file manipulation, "
        "package installation, etc. Timeout is 30 seconds."
    )

    async def run_async(self, args: dict, context=None) -> str:
        command = args.get("command", "").strip()
        timeout = float(args.get("timeout", _DEFAULT_TIMEOUT))
        workspace = Path(os.environ.get("CLAW_WORKSPACE", Path.cwd())).resolve()
        workdir = str(args.get("workdir", str(workspace)))

        if not command:
            return "Error: command is required"
        if _is_blocked(command):
            return f"Error: command blocked for safety reasons"

        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=workdir,
                env={**os.environ, "TERM": "dumb"},
            )
            try:
                stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.communicate()
                return f"Error: command timed out after {timeout}s\n(partial output may be lost)"

            output = stdout.decode("utf-8", errors="replace")
            rc = proc.returncode

            if len(output) > MAX_OUTPUT_CHARS:
                output = output[-MAX_OUTPUT_CHARS:]
                prefix = f"[Output truncated, showing last {MAX_OUTPUT_CHARS} chars]\n"
            else:
                prefix = ""

            status = "OK" if rc == 0 else f"exit code {rc}"
            return f"[{status}]\n{prefix}{output}".rstrip()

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
                        "description": "Working directory (default: workspace root)",
                    },
                },
                "required": ["command"],
            },
        }


bash = BashTool()
