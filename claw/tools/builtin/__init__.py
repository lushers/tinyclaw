"""
内置工具集 - 开箱即用的核心工具

文件系统：  read_file, write_file, edit_file, list_files
Shell：     bash
网络：      web_search, web_fetch
消息：      message（LLM 主动发送中间消息）
子代理：    SpawnAgentTool（通过 SubagentRegistry.make_spawn_tool() 获取）

使用示例：
    from claw.tools.builtin import read_file, bash, web_search

    agent = LlmAgent(
        name="coder",
        instruction="你是一个编程助手",
        model=llm,
        tools=[read_file, write_file, edit_file, bash, web_search],
    )
"""

from .file_tools import read_file, write_file, edit_file, list_files
from .bash_tool import bash
from .web_tools import web_search, web_fetch
from .message_tool import message

__all__ = [
    "read_file",
    "write_file",
    "edit_file",
    "list_files",
    "bash",
    "web_search",
    "web_fetch",
    "message",
]
