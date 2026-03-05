"""
claw/tools/mcp.py - MCP (Model Context Protocol) 工具集成

将任意 MCP 服务器的工具透明代理为 tinyclaw 原生工具，
实现零代码扩展 Agent 工具生态。

支持两种传输方式：
  stdio  — 启动子进程（本地命令）
  http   — 连接 Streamable HTTP 端点（远程服务）

依赖：mcp（pip install mcp）

使用示例（tiny_adk.yaml）：
  mcp:
    servers:
      - name: github
        type: stdio
        command: npx
        args: ["-y", "@modelcontextprotocol/server-github"]
        env:
          GITHUB_TOKEN: "ghp_..."
      - name: my_service
        type: http
        url: "http://localhost:3000/mcp"
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import AsyncExitStack
from typing import Any, Optional

from tiny_adk import BaseTool

logger = logging.getLogger(__name__)

_TOOL_TIMEOUT = 30  # 单个工具调用超时（秒）


class MCPToolWrapper(BaseTool):
    """将 MCP 服务器的单个工具包装为 tinyclaw BaseTool。"""

    # Pydantic 不允许任意类型字段存储 session，用 model_config 绕过
    model_config = {"arbitrary_types_allowed": True}

    _original_name: str = ""
    _schema: dict = {}
    _session: Any = None
    _tool_timeout: int = _TOOL_TIMEOUT

    def __init__(
        self,
        *,
        name: str,
        description: str,
        original_name: str,
        schema: dict,
        session: Any,
        tool_timeout: int = _TOOL_TIMEOUT,
    ) -> None:
        super().__init__(name=name, description=description)
        object.__setattr__(self, "_original_name", original_name)
        object.__setattr__(self, "_schema", schema)
        object.__setattr__(self, "_session", session)
        object.__setattr__(self, "_tool_timeout", tool_timeout)

    def to_function_declaration(self) -> dict:
        input_schema = self._schema or {"type": "object", "properties": {}}
        return {
            "name": self.name,
            "description": self.description,
            "parameters": input_schema,
        }

    async def run_async(self, args: dict, context=None) -> str:
        try:
            result = await asyncio.wait_for(
                self._session.call_tool(self._original_name, arguments=args),
                timeout=self._tool_timeout,
            )
        except asyncio.TimeoutError:
            return f"(MCP tool '{self.name}' timed out after {self._tool_timeout}s)"
        except Exception as exc:
            return f"Error calling MCP tool '{self.name}': {exc}"

        # 用 hasattr 而非 isinstance，避免强依赖 mcp.types
        parts: list[str] = []
        for block in result.content:
            if hasattr(block, "text"):
                parts.append(block.text)
            else:
                parts.append(str(block))
        return "\n".join(parts) or "(no output)"


async def connect_mcp_servers(
    servers: list[dict],
    stack: AsyncExitStack,
    tool_timeout: int = _TOOL_TIMEOUT,
) -> list[MCPToolWrapper]:
    """
    连接多个 MCP 服务器并返回包装好的工具列表。

    Args:
        servers:      服务器配置列表（见模块文档）
        stack:        AsyncExitStack，用于管理连接生命周期
        tool_timeout: 单工具调用超时（秒）

    Returns:
        所有成功注册的 MCPToolWrapper 实例列表
    """
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
    except ImportError:
        raise ImportError(
            "MCP support requires the 'mcp' package: pip install mcp"
        )

    if not servers:
        return []

    tools: list[MCPToolWrapper] = []

    for cfg in servers:
        name = cfg.get("name", "mcp")
        transport = cfg.get("type", "stdio")

        try:
            if transport == "stdio":
                params = StdioServerParameters(
                    command=cfg["command"],
                    args=cfg.get("args", []),
                    env=cfg.get("env") or None,
                )
                read, write = await stack.enter_async_context(stdio_client(params))

            elif transport == "http":
                try:
                    from mcp.client.streamable_http import streamable_http_client
                except ImportError:
                    from mcp.client.http import http_client as streamable_http_client  # type: ignore

                import httpx

                http_client = await stack.enter_async_context(
                    httpx.AsyncClient(
                        headers=cfg.get("headers") or None,
                        follow_redirects=True,
                        timeout=None,
                    )
                )
                read, write, _ = await stack.enter_async_context(
                    streamable_http_client(cfg["url"], http_client=http_client)
                )

            else:
                logger.warning("MCP server '%s': unknown transport type '%s', skipping", name, transport)
                continue

            session: ClientSession = await stack.enter_async_context(
                ClientSession(read, write)
            )
            await session.initialize()

            tool_list = await session.list_tools()
            for tool_def in tool_list.tools:
                wrapper = MCPToolWrapper(
                    name=f"mcp_{name}_{tool_def.name}",
                    description=tool_def.description or tool_def.name,
                    original_name=tool_def.name,
                    schema=tool_def.inputSchema or {"type": "object", "properties": {}},
                    session=session,
                    tool_timeout=tool_timeout,
                )
                tools.append(wrapper)

            logger.info(
                "MCP server '%s': connected, %d tools registered", name, len(tool_list.tools)
            )

        except ImportError:
            raise
        except Exception as exc:
            logger.warning("MCP server '%s': failed to connect: %s", name, exc)

    return tools
