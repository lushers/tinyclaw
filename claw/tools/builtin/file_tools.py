"""
claw/tools/builtin/file_tools.py - 文件系统工具

read_file   读取文件内容
write_file  写入/覆盖文件
edit_file   精确字符串替换（diff 风格）
list_files  列出目录内容

安全约束：操作路径限制在 `workspace` 根目录内（默认 cwd）。
"""

from __future__ import annotations

import difflib
import os
from pathlib import Path
from typing import Optional

from tiny_adk import BaseTool

MAX_READ_BYTES = 100_000   # 单次读取最大字节数
MAX_WRITE_BYTES = 500_000  # 单次写入最大字节数


def _workspace() -> Path:
    """运行时获取工作区根目录（支持热更新环境变量）。"""
    return Path(os.environ.get("CLAW_WORKSPACE", Path.cwd())).resolve()


def _safe_path(path_str: str) -> Path:
    """解析并验证路径在工作区内，防止路径穿越攻击。"""
    ws = _workspace()
    p = (ws / path_str).resolve()
    if not str(p).startswith(str(ws)):
        raise PermissionError(
            f"Path '{path_str}' is outside workspace '{ws}'"
        )
    return p


# ── read_file ─────────────────────────────────────────────────────────────────

class ReadFileTool(BaseTool):
    name: str = "read_file"
    description: str = (
        "Read the content of a file. Returns the text content. "
        "Use relative paths from the workspace root."
    )

    async def run_async(self, args: dict, context=None) -> str:
        path_str = args.get("path", "")
        start_line: Optional[int] = args.get("start_line")
        end_line: Optional[int] = args.get("end_line")

        if not path_str:
            return "Error: path is required"
        try:
            p = _safe_path(path_str)
            if not p.exists():
                return f"Error: file not found: {path_str}"
            if not p.is_file():
                return f"Error: not a file: {path_str}"

            size = p.stat().st_size
            if size > MAX_READ_BYTES:
                return (
                    f"Warning: file is large ({size} bytes), "
                    f"returning first {MAX_READ_BYTES} bytes.\n"
                    + p.read_bytes()[:MAX_READ_BYTES].decode("utf-8", errors="replace")
                )

            content = p.read_text(encoding="utf-8", errors="replace")

            if start_line is not None or end_line is not None:
                lines = content.splitlines(keepends=True)
                s = (start_line or 1) - 1
                e = end_line or len(lines)
                content = "".join(lines[s:e])
                return f"[Lines {s+1}-{e} of {path_str}]\n{content}"

            return content

        except PermissionError as exc:
            return f"Error: {exc}"
        except Exception as exc:
            return f"Error reading {path_str}: {exc}"

    def to_function_declaration(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path relative to workspace"},
                    "start_line": {"type": "integer", "description": "First line to read (1-indexed, optional)"},
                    "end_line": {"type": "integer", "description": "Last line to read (inclusive, optional)"},
                },
                "required": ["path"],
            },
        }


# ── write_file ────────────────────────────────────────────────────────────────

class WriteFileTool(BaseTool):
    name: str = "write_file"
    description: str = (
        "Write content to a file (overwrites existing content). "
        "Parent directories are created automatically."
    )

    async def run_async(self, args: dict, context=None) -> str:
        path_str = args.get("path", "")
        content = args.get("content", "")

        if not path_str:
            return "Error: path is required"
        if len(content.encode()) > MAX_WRITE_BYTES:
            return f"Error: content too large (max {MAX_WRITE_BYTES} bytes)"
        try:
            p = _safe_path(path_str)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            return f"OK: wrote {len(content)} chars to {path_str}"
        except PermissionError as exc:
            return f"Error: {exc}"
        except Exception as exc:
            return f"Error writing {path_str}: {exc}"

    def to_function_declaration(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path relative to workspace"},
                    "content": {"type": "string", "description": "Content to write"},
                },
                "required": ["path", "content"],
            },
        }


# ── edit_file ─────────────────────────────────────────────────────────────────

class EditFileTool(BaseTool):
    name: str = "edit_file"
    description: str = (
        "Replace an exact string in a file with new text. "
        "old_string must uniquely match one location in the file."
    )

    async def run_async(self, args: dict, context=None) -> str:
        path_str = args.get("path", "")
        old_string = args.get("old_string", "")
        new_string = args.get("new_string", "")

        if not path_str:
            return "Error: path is required"
        if not old_string:
            return "Error: old_string is required"
        try:
            p = _safe_path(path_str)
            if not p.exists():
                return f"Error: file not found: {path_str}"

            original = p.read_text(encoding="utf-8")
            count = original.count(old_string)
            if count == 0:
                return self._not_found_message(old_string, original, path_str)
            if count > 1:
                return (
                    f"Error: old_string matches {count} locations. "
                    "Provide more context to make it unique."
                )

            updated = original.replace(old_string, new_string, 1)
            p.write_text(updated, encoding="utf-8")
            return f"OK: replaced 1 occurrence in {path_str}"
        except PermissionError as exc:
            return f"Error: {exc}"
        except Exception as exc:
            return f"Error editing {path_str}: {exc}"

    @staticmethod
    def _not_found_message(old_string: str, content: str, path: str) -> str:
        """当 old_string 未找到时，用 difflib 找最相似段落提示 LLM 自我修正。"""
        old_lines = old_string.splitlines()
        content_lines = content.splitlines()
        window = len(old_lines) or 1

        best_ratio = 0.0
        best_start = 0
        for i in range(max(1, len(content_lines) - window + 1)):
            chunk = content_lines[i : i + window]
            ratio = difflib.SequenceMatcher(None, old_lines, chunk).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_start = i

        if best_ratio > 0.4:
            best_chunk = content_lines[best_start : best_start + window]
            diff_lines = list(
                difflib.unified_diff(
                    best_chunk,
                    old_lines,
                    fromfile=f"{path} (closest match, similarity {best_ratio:.0%})",
                    tofile="your old_string",
                    lineterm="",
                )
            )
            diff_text = "\n".join(diff_lines[:40])
            return (
                f"Error: old_string not found in {path}.\n"
                f"Closest match (similarity {best_ratio:.0%}) differs:\n"
                f"```diff\n{diff_text}\n```\n"
                "Adjust old_string to match the file exactly, then retry."
            )
        return (
            f"Error: old_string not found in {path} and no similar content found. "
            "Use read_file to inspect the current content first."
        )

    def to_function_declaration(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path relative to workspace"},
                    "old_string": {"type": "string", "description": "Exact text to find (must be unique in file)"},
                    "new_string": {"type": "string", "description": "Replacement text"},
                },
                "required": ["path", "old_string", "new_string"],
            },
        }


# ── list_files ────────────────────────────────────────────────────────────────

class ListFilesTool(BaseTool):
    name: str = "list_files"
    description: str = (
        "List files and directories. Optionally filter by glob pattern."
    )

    async def run_async(self, args: dict, context=None) -> str:
        path_str = args.get("path", ".")
        pattern = args.get("pattern", "*")
        recursive = args.get("recursive", False)

        try:
            p = _safe_path(path_str)
            if not p.exists():
                return f"Error: path not found: {path_str}"

            if recursive:
                entries = sorted(p.rglob(pattern))
            else:
                entries = sorted(p.glob(pattern))

            if not entries:
                return f"No files found in '{path_str}' matching '{pattern}'"

            ws = _workspace()
            lines = []
            for entry in entries[:200]:  # 最多返回 200 条
                rel = entry.relative_to(ws)
                suffix = "/" if entry.is_dir() else f"  ({entry.stat().st_size} bytes)"
                lines.append(f"{rel}{suffix}")

            header = f"Files in '{path_str}' (pattern='{pattern}'):"
            return header + "\n" + "\n".join(lines)
        except PermissionError as exc:
            return f"Error: {exc}"
        except Exception as exc:
            return f"Error listing {path_str}: {exc}"

    def to_function_declaration(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directory path (default: workspace root)"},
                    "pattern": {"type": "string", "description": "Glob pattern (default: '*')"},
                    "recursive": {"type": "boolean", "description": "Recurse into subdirectories"},
                },
                "required": [],
            },
        }


# ── 单例导出 ───────────────────────────────────────────────────────────────────
read_file = ReadFileTool()
write_file = WriteFileTool()
edit_file = EditFileTool()
list_files = ListFilesTool()
