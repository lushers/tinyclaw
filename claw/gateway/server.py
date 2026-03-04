"""
claw/gateway/server.py - WebSocket 网关服务器（v2）

对应 OpenClaw src/gateway/
提供两个接口：
  HTTP REST  - 发送消息、查询状态、管理渠道
  WebSocket  - 实时双向通信（流式 Agent 输出、外部 Agent 接入）

v2 改进（借鉴 nanobot ChannelManager 架构）：
  - Gateway 接受 ChannelManager，将渠道生命周期管理委托给它
  - 新增 MessageBus + 总线模式（可选，向后兼容回调模式）
  - 保留 add_channel() 接口（若不传 ChannelManager 则内部创建）
  - /channels/status 接口返回实时连接状态和运行状态

架构（回调模式，原有）：
    ChannelPlugin × N
         │ listen(on_message)
         ▼
    Dispatcher.dispatch(msg, channel)
         │ run_async
         ▼
    Router → ClawRunner → Agent → channel.send()

架构（总线模式，新增）：
    ChannelPlugin × N
         │ _handle_message → bus.publish_inbound
         ▼
    Dispatcher.run_from_bus(bus, channel_manager)
         │ run_async → bus.publish_outbound
         ▼
    ChannelManager._dispatch_outbound → channel.send()
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Optional

try:
    from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
    from fastapi.responses import JSONResponse
    from pydantic import BaseModel as PydanticModel
    FASTAPI_AVAILABLE = True
except ImportError:
    FASTAPI_AVAILABLE = False

if TYPE_CHECKING:
    from claw.auto_reply.dispatch import Dispatcher
    from claw.channels.base import ChannelPlugin
    from claw.channels.bus import MessageBus
    from claw.channels.manager import ChannelManager
    from claw.routing.resolve_route import Router
    from claw.hooks.registry import HookRegistry

logger = logging.getLogger(__name__)


def _require_fastapi():
    if not FASTAPI_AVAILABLE:
        raise ImportError(
            "fastapi 和 uvicorn 是必需依赖。"
            "安装命令：pip install fastapi uvicorn"
        )


# ==================== REST 请求模型 ====================

if FASTAPI_AVAILABLE:
    class SendMessageRequest(PydanticModel):
        channel_id: str
        peer_id: str
        text: str

    class RunAgentRequest(PydanticModel):
        user_id: str
        session_id: str
        message: str
        stream: bool = True


# ==================== Gateway ====================

class Gateway:
    """
    网关（v2）：管理多个渠道，统一收发消息，提供 HTTP/WS 接口。

    支持两种使用方式：

    方式 1 — 传入 ChannelManager（推荐，支持总线模式）：
        bus = MessageBus()
        manager = ChannelManager(bus, send_tool_hints=True)
        manager.register(TelegramChannel(token="..."))

        gw = Gateway(dispatcher=dispatcher, channel_manager=manager, bus=bus)
        await gw.run()

    方式 2 — 直接 add_channel（原有接口，回调模式，向后兼容）：
        gw = Gateway(dispatcher=dispatcher)
        gw.add_channel(TelegramChannel(token="..."))
        gw.add_channel(DiscordChannel(token="..."))
        await gw.run(host="0.0.0.0", port=18789)
    """

    def __init__(
        self,
        dispatcher: "Dispatcher",
        hooks: Optional["HookRegistry"] = None,
        title: str = "python-claw gateway",
        channel_manager: Optional["ChannelManager"] = None,
        bus: Optional["MessageBus"] = None,
    ) -> None:
        _require_fastapi()
        self._dispatcher = dispatcher
        self._hooks = hooks
        self._bus = bus
        self._ws_clients: list[WebSocket] = []
        self._app = self._build_app(title)

        # 优先使用外部传入的 ChannelManager，否则内部创建（回调模式兼容）
        if channel_manager is not None:
            self._channel_manager = channel_manager
        else:
            from claw.channels.manager import ChannelManager as CM
            self._channel_manager = CM(bus=bus)

    def add_channel(self, channel: "ChannelPlugin") -> "Gateway":
        """注册渠道（向后兼容接口，委托给 ChannelManager）。"""
        self._channel_manager.register(channel)
        return self

    @property
    def app(self) -> "FastAPI":
        """返回 FastAPI 实例（可挂载到现有 ASGI 应用）。"""
        return self._app

    async def run(self, host: str = "127.0.0.1", port: int = 18789) -> None:
        """启动网关（启动所有渠道 + HTTP 服务）。"""
        import uvicorn
        if self._hooks:
            await self._hooks.emit("gateway_start", port=port)

        tasks: list[asyncio.Task] = []

        if self._bus is not None:
            # 总线模式：Dispatcher 从 bus 消费消息
            tasks.append(
                asyncio.create_task(
                    self._dispatcher.run_from_bus(self._bus, self._channel_manager)
                )
            )
            tasks.append(
                asyncio.create_task(self._channel_manager.start_all())
            )
            logger.info("[Gateway] 以总线模式启动（MessageBus + ChannelManager）")
        else:
            # 回调模式：直接为每个渠道启动监听 task
            for ch in self._channel_manager.channels.values():
                tasks.append(
                    asyncio.create_task(self._start_channel_callback(ch))
                )
            logger.info("[Gateway] 以回调模式启动（直接 listen 回调）")

        config = uvicorn.Config(self._app, host=host, port=port, log_level="info")
        server = uvicorn.Server(config)

        try:
            await asyncio.gather(server.serve(), *tasks)
        finally:
            await self._channel_manager.stop_all()
            if self._hooks:
                await self._hooks.emit("gateway_stop")

    # ==================== FastAPI 应用构建 ====================

    def _build_app(self, title: str) -> "FastAPI":
        @asynccontextmanager
        async def lifespan(app: FastAPI):
            logger.info("[Gateway] 启动: %s", title)
            yield
            logger.info("[Gateway] 已停止")

        app = FastAPI(title=title, lifespan=lifespan)
        self._register_routes(app)
        return app

    def _register_routes(self, app: "FastAPI") -> None:
        gw = self

        # ── REST ──────────────────────────────────────────────

        @app.get("/health")
        async def health():
            return {
                "status": "ok",
                "channels": gw._channel_manager.enabled_channels,
                "mode": "bus" if gw._bus else "callback",
            }

        @app.get("/channels/status")
        async def channels_status():
            return await gw._channel_manager.get_status_all()

        @app.post("/message/send")
        async def send_message(req: SendMessageRequest):
            channel = gw._channel_manager.get_channel(req.channel_id)
            if not channel:
                raise HTTPException(404, f"渠道 '{req.channel_id}' 不存在")
            from claw.channels.base import OutboundMessage
            await channel.send(OutboundMessage(
                peer_id=req.peer_id,
                text=req.text,
                channel_id=req.channel_id,
            ))
            return {"ok": True}

        # ── WebSocket ─────────────────────────────────────────

        @app.websocket("/ws")
        async def websocket_endpoint(ws: WebSocket):
            await ws.accept()
            gw._ws_clients.append(ws)
            logger.info("[Gateway] WS 客户端已连接: %s", ws.client)
            try:
                while True:
                    data = await ws.receive_text()
                    await gw._handle_ws_message(ws, data)
            except WebSocketDisconnect:
                gw._ws_clients.remove(ws)
                logger.info("[Gateway] WS 客户端已断开: %s", ws.client)

    async def _handle_ws_message(self, ws: "WebSocket", raw: str) -> None:
        """处理 WebSocket 客户端发来的消息（agent 直接调用接口）。"""
        try:
            data = json.loads(raw)
            method = data.get("method")

            if method == "agent.run":
                user_id = data["user_id"]
                session_id = data["session_id"]
                message = data["message"]

                from claw.routing.session_key import SessionKey
                key = SessionKey(channel_id="ws", account_id="gateway", peer_id=user_id)
                runner = self._dispatcher._router.resolve(key)
                if runner is None:
                    await ws.send_json({"error": "未找到 runner"})
                    return

                await self._dispatcher._ensure_session(runner.app_name, user_id, session_id)

                async for event in runner.run_async(user_id, session_id, message):
                    await ws.send_json({
                        "type": event.event_type.value,
                        "content": event.content if isinstance(event.content, str) else str(event.content),
                        "partial": getattr(event, "partial", False),
                    })
                await ws.send_json({"type": "agent_end"})

            else:
                await ws.send_json({"error": f"未知方法: {method}"})

        except Exception as e:
            logger.error("[Gateway] WS 处理异常: %s", e, exc_info=True)
            await ws.send_json({"error": str(e)})

    async def _start_channel_callback(self, channel: "ChannelPlugin") -> None:
        """回调模式：启动单个渠道的监听循环（原有逻辑）。"""
        await channel.start()

        async def on_message(msg):
            asyncio.create_task(self._dispatcher.dispatch(msg, channel))

        try:
            await channel.listen(on_message)
        except Exception as e:
            logger.error("[Gateway] 渠道 '%s' 出错: %s", channel.channel_id, e, exc_info=True)
        finally:
            await channel.stop()
